"""AOSS: SigV4 signing, ListObjectsV2 parsing and paging, error hints, the scanner and its
passes over large buckets, secrecy.

No test touches the network: requests go to a fake opener, or to an HTTP server on
127.0.0.1 started by the test itself.
"""

import base64
import bisect
import codecs
import configparser
import http.client
import http.server
import io
import json
import logging
import os
import shlex
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import traceback
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from _util import NOW

from scpanel import aoss, demo, paths
from scpanel import config as config_mod
from scpanel.config import ConfigStore
from scpanel.store import Store

# Example credentials from the AWS documentation (public values, not real keys).
AKID = "AKIDEXAMPLE"
SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
CREDS = aoss.Credentials(AKID, SECRET)
ENDPOINT = "https://aoss.cn-sh-01b.sensecoreapi-oss.cn"
NS = "http://s3.amazonaws.com/doc/2006-03-01/"


def page_xml(objects, truncated=False, token=None, encoded=True, ns=True, prev=None):
    """A ListObjectsV2 reply. ``objects`` are (key, size); keys are encoded like AOSS does."""
    rows = []
    for key, size in objects:
        shown = urllib.parse.quote_plus(key, safe="/") if encoded else key.replace("&", "&amp;").replace("<", "&lt;")
        rows.append("<Contents><Key>%s</Key><LastModified>2026-12-01T00:00:00.000Z</LastModified>"
                    "<ETag>&quot;0&quot;</ETag><Size>%d</Size><StorageClass>STANDARD</StorageClass></Contents>"
                    % (shown, size))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<ListBucketResult%s><Name>demo-bucket</Name><Prefix></Prefix>'
            '<KeyCount>%d</KeyCount><MaxKeys>1000</MaxKeys>%s<IsTruncated>%s</IsTruncated>%s%s%s</ListBucketResult>'
            % (' xmlns="%s"' % NS if ns else "", len(objects), "<EncodingType>url</EncodingType>" if encoded else "",
               "true" if truncated else "false",
               "<ContinuationToken>%s</ContinuationToken>" % prev if prev else "",
               "<NextContinuationToken>%s</NextContinuationToken>" % token if token else "",
               "".join(rows))).encode("utf-8")


def error_xml(code, extra=""):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>%s</Code><Message>m</Message>%s'
            '<RequestId>0</RequestId></Error>' % (code, extra)).encode("utf-8")


class Reply(io.BytesIO):
    def __init__(self, body, status=200):
        io.BytesIO.__init__(self, body)
        self.status = status

    def getcode(self):
        return self.status


def expected_authorization(req, creds=CREDS, region="cn-sh-01b"):
    """Recompute the signature from the request as the server sees it (URL and headers)."""
    parts = urllib.parse.urlsplit(req.full_url)
    params = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    headers = {"host": req.get_header("Host"), "x-amz-date": req.get_header("X-amz-date"),
               "x-amz-content-sha256": req.get_header("X-amz-content-sha256")}
    path = urllib.parse.unquote(parts.path)
    return aoss.authorization(creds, "GET", path, params, headers, region, headers["x-amz-date"])


class FakeOpener:
    """Calls ``responder(req)`` for each request; it returns (status, body) or raises."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        self.timeouts = []

    def open(self, req, data=None, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        status, body = self.responder(req)
        if status >= 300:
            raise urllib.error.HTTPError(req.full_url, status, "error", http.client.HTTPMessage(), io.BytesIO(body))
        return Reply(body, status)


def query_of(req):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.full_url).query))


def pager(pages):
    """Responder serving ``pages`` (lists of objects) in order, linked by continuation tokens."""
    def respond(req):
        q = query_of(req)
        i = int(q.get("continuation-token", "tok0")[3:])
        more = i + 1 < len(pages)
        return 200, page_xml(pages[i], truncated=more, token="tok%d" % (i + 1) if more else None,
                             prev=q.get("continuation-token"))
    return respond


def listing(client, bucket, prefix="", max_pages=20, stop=None):
    """One round of a new pass, in the shape the page gets."""
    p = aoss.new_pass(NOW)
    return aoss.pass_result(p, prefix, aoss.scan_round(client, bucket, prefix, p, max_pages, stop))


class SigV4Tests(unittest.TestCase):
    """Against the test vectors published by AWS (signature version 4 test suite and the S3
    examples of header-based authentication)."""

    def test_signing_key(self):
        key = aoss.signing_key(SECRET, "20120215", "us-east-1", "iam")
        self.assertEqual(key.hex(), "f4780e2d9f65fa895f9c67b32ce1baf0b0d8a43505a000a1a9e090d414db404d")

    def test_get_vanilla(self):
        headers = {"Host": "example.amazonaws.com", "X-Amz-Date": "20150830T123600Z"}
        canonical, signed = aoss.canonical_request("GET", "/", [], headers, aoss.EMPTY_SHA256)
        self.assertEqual(canonical, "GET\n/\n\nhost:example.amazonaws.com\nx-amz-date:20150830T123600Z\n\n"
                                    "host;x-amz-date\n" + aoss.EMPTY_SHA256)
        scope = aoss.credential_scope("20150830T123600Z", "us-east-1", "service")
        self.assertEqual(aoss.string_to_sign("20150830T123600Z", scope, canonical),
                         "AWS4-HMAC-SHA256\n20150830T123600Z\n20150830/us-east-1/service/aws4_request\n"
                         "bb579772317eb040ac9ed261061d46c1f17a8133879d6129b6e1c25292927e63")
        self.assertEqual(aoss.authorization(CREDS, "GET", "/", [], headers, "us-east-1", "20150830T123600Z",
                                            service="service"),
                         "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
                         "SignedHeaders=host;x-amz-date, "
                         "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")

    def test_get_vanilla_query_order_key_case(self):
        headers = {"Host": "example.amazonaws.com", "X-Amz-Date": "20150830T123600Z"}
        auth = aoss.authorization(CREDS, "GET", "/", [("Param2", "value2"), ("Param1", "value1")], headers,
                                  "us-east-1", "20150830T123600Z", service="service")
        self.assertTrue(auth.endswith("Signature=b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"))

    def test_s3_examples(self):
        s3 = aoss.Credentials("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
        when = "20130524T000000Z"
        get = {"Host": "examplebucket.s3.amazonaws.com", "Range": "bytes=0-9",
               "x-amz-content-sha256": aoss.EMPTY_SHA256, "x-amz-date": when}
        auth = aoss.authorization(s3, "GET", "/test.txt", [], get, "us-east-1", when)
        self.assertIn("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date", auth)
        self.assertTrue(auth.endswith("Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"))
        listing = {"Host": "examplebucket.s3.amazonaws.com", "x-amz-content-sha256": aoss.EMPTY_SHA256,
                   "x-amz-date": when}
        auth = aoss.authorization(s3, "GET", "/", [("max-keys", "2"), ("prefix", "J")], listing, "us-east-1", when)
        self.assertTrue(auth.endswith("Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"))

    def test_query_and_path_encoding(self):
        q = aoss.canonical_query([("prefix", "中文 资料/a+b~c"), ("continuation-token", "a/b=="), ("list-type", "2")])
        self.assertEqual(q, "continuation-token=a%2Fb%3D%3D&list-type=2&prefix=%E4%B8%AD%E6%96%87%20%E8%B5%84%E6%96%99"
                            "%2Fa%2Bb~c")
        self.assertEqual(aoss.canonical_uri("/my-bucket"), "/my-bucket")
        self.assertEqual(aoss.canonical_uri(""), "/")
        # Header values are trimmed and inner runs of spaces collapsed.
        canonical, _ = aoss.canonical_request("GET", "/", [], {"Host": " a.example ", "X-A": "x   y"}, "p")
        self.assertIn("host:a.example\nx-a:x y\n", canonical)


class ParseTests(unittest.TestCase):
    def test_keys_sizes_and_paging_fields(self):
        body = page_xml([("a/1.bin", 10), ("中文 资料/说明 文档.md", 5), ("x+y%z", 1)], truncated=True, token="t1")
        page = aoss.parse_list(body)
        self.assertEqual(page["objects"], [("a/1.bin", 10), ("中文 资料/说明 文档.md", 5), ("x+y%z", 1)])
        self.assertTrue(page["truncated"])
        self.assertEqual(page["token"], "t1")

    def test_without_namespace_and_without_encoding(self):
        page = aoss.parse_list(page_xml([("100%/a b", 3)], encoded=False, ns=False))
        self.assertEqual(page["objects"], [("100%/a b", 3)])  # not decoded: the reply did not encode it
        self.assertFalse(page["truncated"])
        self.assertIsNone(page["token"])

    def test_bad_replies(self):
        for body in (b"", b"not xml", b"<Other/>",
                     b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ListBucketResult/>',
                     page_xml([("a", 1)]).replace(b"<Size>1</Size>", b"<Size>x</Size>"),
                     page_xml([("a", 1)]).replace(b"<Size>1</Size>", b""),
                     page_xml([("a", 1)]).replace(b"<Size>1</Size>", b"<Size>-1</Size>")):
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.parse_list(body)
            self.assertEqual(ctx.exception.kind, "parse", body)

    def test_error_document_with_status_200(self):
        with self.assertRaises(aoss.AossError) as ctx:
            aoss.parse_list(error_xml("SlowDown"))
        self.assertEqual(ctx.exception.kind, "rate_limited")


class AggregationTests(unittest.TestCase):
    def test_folder_of(self):
        self.assertEqual(aoss.folder_of("proj/a/b.bin"), "proj/")
        self.assertEqual(aoss.folder_of("top.txt"), "")
        self.assertEqual(aoss.folder_of("proj/"), "proj/")
        self.assertEqual(aoss.folder_of("proj/run1/x.pt", "proj/"), "run1/")
        self.assertEqual(aoss.folder_of("proj/file.txt", "proj/"), "")

    def test_folder_rows_keep_the_largest(self):
        folders = {"f%02d/" % i: [i * 10, i] for i in range(1, 61)}
        rows, other = aoss.folder_rows(folders, limit=50)
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[0], {"name": "f60/", "bytes": 600, "objects": 60, "truncated": False})
        self.assertEqual(other, {"folders": 10, "bytes": sum(i * 10 for i in range(1, 11)),
                                 "objects": sum(range(1, 11)), "truncated": False})
        self.assertIsNone(aoss.folder_rows({"a/": [1, 1]})[1])
        rows, other = aoss.folder_rows(folders, limit=50, growing={"", "f59/"})
        self.assertEqual([r["name"] for r in rows if r["truncated"]], ["f59/"])
        self.assertTrue(other["truncated"])  # more small folders may follow


class ClientTests(unittest.TestCase):
    def client(self, responder, **kw):
        opener = FakeOpener(responder)
        return aoss.AossClient(kw.pop("endpoint", ENDPOINT), "cn-sh-01b", CREDS, opener=opener,
                               clock=lambda: NOW, **kw), opener

    def test_request_is_signed_and_virtual_hosted(self):
        def respond(req):
            self.assertEqual(req.get_header("Authorization"), expected_authorization(req))
            return 200, page_xml([("a/1", 1)])
        client, opener = self.client(respond)
        client.list_page("demo-bucket", "proj/", token="t/1=")
        req = opener.requests[0]
        parts = urllib.parse.urlsplit(req.full_url)
        self.assertEqual(parts.scheme, "https")
        self.assertEqual(parts.hostname, "demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn")
        self.assertEqual(parts.path, "/")
        q = dict(urllib.parse.parse_qsl(parts.query))
        self.assertEqual(q, {"list-type": "2", "max-keys": "1000", "encoding-type": "url", "prefix": "proj/",
                             "continuation-token": "t/1="})
        self.assertEqual(req.get_header("X-amz-content-sha256"), aoss.EMPTY_SHA256)
        self.assertEqual(req.get_header("X-amz-date"), aoss.amz_date(NOW))
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(opener.timeouts, [aoss.REQUEST_TIMEOUT])
        self.assertIn("Credential=%s/%s/cn-sh-01b/s3/aws4_request" % (AKID, aoss.amz_date(NOW)[:8]),
                      req.get_header("Authorization"))
        self.assertEqual(client.requests, 1)

    def test_path_style_and_dotted_buckets(self):
        def respond(req):
            self.assertEqual(req.get_header("Authorization"), expected_authorization(req))
            return 200, page_xml([])
        client, opener = self.client(respond, path_style=True)
        client.list_page("demo-bucket")
        parts = urllib.parse.urlsplit(opener.requests[0].full_url)
        self.assertEqual((parts.hostname, parts.path), ("aoss.cn-sh-01b.sensecoreapi-oss.cn", "/demo-bucket"))
        client, opener = self.client(respond)
        client.list_page("demo.bucket")  # a wildcard certificate does not cover two labels
        parts = urllib.parse.urlsplit(opener.requests[0].full_url)
        self.assertEqual((parts.hostname, parts.path), ("aoss.cn-sh-01b.sensecoreapi-oss.cn", "/demo.bucket"))
        client, opener = self.client(respond, endpoint="https://aoss.cn-sh-01b.sensecoreapi-oss.cn:8443")
        client.list_page("demo-bucket")
        self.assertEqual(opener.requests[0].get_header("Host"), "demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn:8443")

    def test_pagination(self):
        pages = [[("a/%d" % i, 1) for i in range(1000)], [("b/%d" % i, 2) for i in range(1000)], [("c", 5)]]
        client, opener = self.client(pager(pages))
        r = listing(client, "demo-bucket")
        self.assertEqual((r["objects"], r["total_bytes"], r["pages"], r["truncated"]), (2001, 3005, 3, False))
        self.assertEqual([f["name"] for f in r["folders"]], ["b/", "a/", ""])
        self.assertEqual(r["folders_total"], 3)
        self.assertEqual([query_of(r).get("continuation-token") for r in opener.requests], [None, "tok1", "tok2"])

    def test_page_cap_gives_lower_bounds(self):
        pages = [[("a/%d" % (1000 * p + i), 1) for i in range(1000)] for p in range(1, 6)]
        client, opener = self.client(pager(pages))
        r = listing(client, "demo-bucket", max_pages=2)
        self.assertEqual((r["objects"], r["pages"], r["truncated"]), (2000, 2, True))
        self.assertEqual(len(opener.requests), 2)

    def test_server_that_gives_no_way_on(self):
        for token in (None, "same"):
            def respond(req, token=token):
                return 200, page_xml([("a", 1)], truncated=True, token=token)
            client, opener = self.client(respond)
            p = aoss.new_pass(NOW)
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.scan_round(client, "demo-bucket", "", p, 10)
            self.assertEqual(ctx.exception.kind, "cut_off")
            self.assertEqual((p["objects"], p["bytes"]), (1, 1))  # what was listed is a lower bound
            self.assertLessEqual(len(opener.requests), 3)

    def test_unordered_server_that_starts_again(self):
        pages = [[("b", 1), ("a", 1)], [("d", 1), ("c", 1)], [("f", 1), ("e", 1)]]
        good = pager(pages)
        self.assertEqual(listing(self.client(good)[0], "demo-bucket")["objects"], 6)

        def respond(req):
            return pager(pages[:1] * 3)(req) if "tok2" in req.full_url else good(req)
        p = aoss.new_pass(NOW)
        with self.assertRaises(aoss.AossError) as ctx:
            aoss.scan_round(self.client(respond)[0], "demo-bucket", "", p, 10)
        self.assertEqual((ctx.exception.kind, p["objects"]), ("cut_off", 4))

    def test_pages_without_objects(self):
        pages = [[("a", 1)], [], [("b", 2)]]
        r = listing(self.client(pager(pages))[0], "demo-bucket")
        self.assertEqual((r["objects"], r["pages"], r["truncated"]), (2, 3, False))
        # For ever: such a pass would never end.
        client, opener = self.client(
            lambda req: (200, page_xml([], truncated=True, token="t%d" % len(opener.requests))))
        with self.assertRaises(aoss.AossError) as ctx:
            listing(client, "demo-bucket", max_pages=7)
        self.assertEqual((ctx.exception.kind, len(opener.requests)), ("cut_off", 7))

    def test_no_request_beyond_the_limit(self):
        # Also when the token has expired and the one request allowed is spent on finding out.
        now = [NOW]
        bucket = FakeBucket(some_objects(3000), lambda: now[0])
        bucket.token_life = 30
        client, opener = self.client(bucket)
        p = aoss.new_pass(NOW)
        ends = []
        for i in range(5):
            ends.append(aoss.scan_round(client, "demo-bucket", "", p, 1))
            self.assertEqual(len(opener.requests), i + 1)
            now[0] += 60
        self.assertEqual((ends, p["pages"], bucket.refused), ([False] * 4 + [True], 3, 2))

    def test_scan_stops_when_asked(self):
        stop = threading.Event()
        stop.set()
        client, _ = self.client(pager([[("a", 1)]]))
        with self.assertRaises(aoss.AossError) as ctx:
            listing(client, "demo-bucket", stop=stop)
        self.assertEqual(ctx.exception.kind, "cancelled")


class ErrorHintTests(unittest.TestCase):
    def refused(self, responder):
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(responder), clock=lambda: NOW)
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page("demo-bucket")
        return ctx.exception

    def test_http_errors(self):
        cases = [
            (403, error_xml("AccessDenied"), "denied", "请问学院的管理员"),
            (403, b"", "denied", "请问学院的管理员"),
            (403, error_xml("SignatureDoesNotMatch"), "signature", "本机时间"),
            (403, error_xml("RequestTimeTooSkewed"), "clock_skew", "自动校时"),
            (403, error_xml("InvalidAccessKeyId"), "invalid_key", "aoss-key"),
            (400, error_xml("AuthorizationHeaderMalformed"), "region", "“区域”"),
            (404, error_xml("NoSuchBucket"), "no_bucket", "桶名"),
            (301, error_xml("PermanentRedirect"), "redirect", "“地址”"),
            (503, error_xml("SlowDown"), "rate_limited", "扫描间隔"),
            (500, error_xml("InternalError"), "server", "InternalError"),
            (502, b"<html>bad gateway</html>", "server", "HTTP 502"),
        ]
        for status, body, kind, words in cases:
            e = self.refused(lambda req, s=status, b=body: (s, b))
            self.assertEqual(e.kind, kind, (status, body))
            self.assertIn(words, e.hint, (status, body))
            self.assertEqual(e.status, status)
            info = e.info(NOW)
            self.assertEqual(info["label"], aoss.ERROR_LABELS[kind])
            self.assertEqual(info["at"], NOW)

    def test_network_errors(self):
        cases = [
            (urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided")), "unreachable", "连不上"),
            (urllib.error.URLError(ConnectionRefusedError(61, "refused")), "unreachable", "内网地址"),
            (urllib.error.URLError(socket.timeout("timed out")), "timeout", "超过"),
            (socket.timeout("timed out"), "timeout", "超过"),
            (urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")), "tls", "证书"),
            (http.client.RemoteDisconnected("closed"), "unreachable", "连不上"),
        ]
        for exc, kind, words in cases:
            def respond(req, exc=exc):
                raise exc
            e = self.refused(respond)
            self.assertEqual(e.kind, kind, exc)
            self.assertIn(words, e.hint, exc)
            self.assertIn("aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)

    def test_missing_and_broken_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "aoss_credentials")
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.load_credentials(path)
            self.assertEqual(ctx.exception.kind, "no_credentials")
            self.assertIn("python3 -m scpanel aoss-key", ctx.exception.hint)
            self.assertIn(path, ctx.exception.hint)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[other]\naws_access_key_id = %s\naws_secret_access_key = %s\n" % (AKID, SECRET))
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.load_credentials(path, "default")
            self.assertEqual(ctx.exception.kind, "no_credentials")
            self.assertIn("[default]", ctx.exception.hint)
            self.assertEqual(aoss.load_credentials(path, "other").key_id, AKID)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[profile work]\naws_access_key_id = %s\naws_secret_access_key = %s\n" % (AKID, SECRET))
            self.assertEqual(aoss.load_credentials(path, "work").secret, SECRET)
            with open(path, "w", encoding="utf-8") as f:
                f.write("[default]\naws_access_key_id = %s\naws_secret_access_key = 密钥\n" % AKID)
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.load_credentials(path)
            self.assertEqual(ctx.exception.kind, "bad_credentials")

    def test_every_kind_has_a_label_and_hint(self):
        for kind in aoss.ERROR_LABELS:
            self.assertTrue(aoss.hint_for(kind))
            self.assertNotEqual(aoss.hint_for(kind), kind)


class SecrecyTests(unittest.TestCase):
    """The AccessKey ID and secret never show up in exceptions, logs or JSON for the page."""

    def assertClean(self, text):
        self.assertNotIn(AKID, text)
        self.assertNotIn(SECRET, text)

    def formatted(self, e):
        return "".join(traceback.format_exception(type(e), e, e.__traceback__))

    def test_credentials_object_hides_both_parts(self):
        self.assertClean(repr(CREDS) + str(CREDS) + "%s %r" % (CREDS, CREDS))

    def test_parse_errors_of_the_credentials_file_are_not_quoted(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "aoss_credentials")
            with open(path, "w", encoding="utf-8") as f:
                f.write("%s %s\n" % (AKID, SECRET))  # no section header: configparser quotes this line
            with self.assertRaises(aoss.AossError) as ctx:
                aoss.load_credentials(path)
            e = ctx.exception
            self.assertEqual(e.kind, "bad_credentials")
            self.assertTrue(e.__suppress_context__)
            self.assertClean(self.formatted(e) + e.hint + json.dumps(e.info()))

    def test_server_error_bodies_are_not_echoed(self):
        body = error_xml("SignatureDoesNotMatch", "<AWSAccessKeyId>%s</AWSAccessKeyId><StringToSign>AWS4-HMAC-SHA256"
                         "</StringToSign><SignatureProvided>x</SignatureProvided>" % AKID)
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(lambda req: (403, body)))
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page("demo-bucket")
        e = ctx.exception
        self.assertEqual((e.kind, e.code), ("signature", "SignatureDoesNotMatch"))
        self.assertClean(self.formatted(e) + e.hint + json.dumps(e.info()))

    def test_library_errors_quoting_headers_are_dropped(self):
        # http.client refuses a header value with a newline and quotes the whole value.
        def respond(req):
            raise ValueError("Invalid header value b'%s'" % req.get_header("Authorization") + SECRET)
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(respond))
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page("demo-bucket")
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertClean(self.formatted(ctx.exception) + ctx.exception.hint)

        def broken(req):
            raise RuntimeError(SECRET)
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(broken))
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page("demo-bucket")
        self.assertEqual(ctx.exception.kind, "server")
        self.assertClean(self.formatted(ctx.exception) + ctx.exception.hint)

    def test_scanner_logs_status_and_history_stay_clean(self):
        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(self.format(record))
        logger = logging.getLogger("scpanel")
        handler = Keep(level=logging.DEBUG)
        old = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        try:
            with tempfile.TemporaryDirectory() as d:
                env = ScannerEnv(d)
                try:
                    aoss.write_credentials(env.cred_path, "default", AKID, SECRET)
                    bodies = [(200, page_xml([("a/1", 1)], truncated=True, token="t")),
                              (403, error_xml("SignatureDoesNotMatch",
                                              "<AWSAccessKeyId>%s</AWSAccessKeyId>" % AKID))]
                    env.responder = lambda req: bodies.pop(0) if bodies else (500, b"")
                    env.scanner.run_scan()
                    with mock.patch.object(aoss, "scan_round", side_effect=ValueError("boom " + SECRET)):
                        env.now[0] += 4000
                        env.scanner.run_scan()
                    status = env.scanner.status(env.cfg.get(), env.now[0])
                    self.assertEqual(status["buckets"][0]["error"]["kind"], "server")
                    history = env.scanner.history(env.cfg.get(), 0)
                    blob = json.dumps([status, history, env.store.kv_get(aoss.STATE_KEY),
                                       env.scanner.doctor_checks(env.cfg.get())], ensure_ascii=False)
                    self.assertClean(blob)
                    with open(env.cfg.path, encoding="utf-8") as f:
                        self.assertClean(f.read())
                finally:
                    env.close()
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old)
        self.assertTrue(any("ValueError at" in r for r in records), records)
        self.assertClean("\n".join(records))


class LocalServerTests(unittest.TestCase):
    """The real urllib path, against an S3-like server on 127.0.0.1 that checks signatures."""

    @classmethod
    def setUpClass(cls):
        pages = [[("proj/%d" % i, 3) for i in range(1000)], [("中文 资料/a b.txt", 7)]]
        test = cls
        test.asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parts = urllib.parse.urlsplit(self.path)
                params = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
                headers = {"host": self.headers["Host"], "x-amz-date": self.headers["X-Amz-Date"],
                           "x-amz-content-sha256": self.headers["X-Amz-Content-Sha256"]}
                want = aoss.authorization(CREDS, "GET", urllib.parse.unquote(parts.path), params, headers,
                                          "cn-sh-01b", headers["x-amz-date"] or "")
                bucket = parts.path.strip("/")
                if bucket == "moved":
                    return self.reply(301, error_xml("PermanentRedirect"), {"Location": "https://elsewhere.test/"})
                if self.headers["Authorization"] != want:
                    return self.reply(403, error_xml("SignatureDoesNotMatch"))
                if bucket == "locked":
                    return self.reply(403, error_xml("AccessDenied"))
                q = dict(params)
                test.asked.append(q)
                i = int(q.get("continuation-token", "tok0")[3:])
                more = i + 1 < len(pages)
                self.reply(200, page_xml(pages[i], truncated=more, token="tok%d" % (i + 1) if more else None))

            def reply(self, status, body, headers=None):
                self.send_response(status)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

        test.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        test.thread = threading.Thread(target=test.httpd.serve_forever, daemon=True)
        test.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def client(self, creds=CREDS):
        # No proxies from the environment, and redirects reported, as build_opener does.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), aoss._NoRedirect())
        return aoss.AossClient("http://127.0.0.1:%d" % self.httpd.server_address[1], "cn-sh-01b", creds,
                               path_style=True, opener=opener, timeout=10)

    def test_scan_over_http(self):
        r = listing(self.client(), "demo-bucket", max_pages=5)
        self.assertEqual((r["objects"], r["total_bytes"], r["pages"], r["truncated"]), (1001, 3007, 2, False))
        self.assertEqual({f["name"] for f in r["folders"]}, {"proj/", "中文 资料/"})

    def test_position_over_http(self):
        # Whatever the key is, the server gets it as it is and finds the signature right.
        for key in ("proj/999", "中文 资料/a b+c&d=e%20.txt", "x/\u00e9~*'()"):
            self.client().list_page("demo-bucket", "中文 资料/", start_after=key)
            self.assertEqual((self.asked[-1]["start-after"], self.asked[-1]["prefix"]), (key, "中文 资料/"))
        self.client().list_page("demo-bucket", token="tok1", start_after="proj/999")
        self.assertNotIn("start-after", self.asked[-1])  # the token is enough

    def test_errors_over_http(self):
        for bucket, creds, kind in (("locked", CREDS, "denied"), ("moved", CREDS, "redirect"),
                                    ("demo-bucket", aoss.Credentials(AKID, "wrong"), "signature")):
            with self.assertRaises(aoss.AossError) as ctx:
                self.client(creds).list_page(bucket)
            self.assertEqual(ctx.exception.kind, kind, bucket)

    def test_default_opener_does_not_follow_redirects(self):
        handlers = [type(h) for h in aoss.build_opener().handlers]
        self.assertIn(aoss._NoRedirect, handlers)
        self.assertNotIn(urllib.request.HTTPRedirectHandler, handlers)


class ScannerEnv:
    """A scanner on a temporary data directory with a fake clock and a fake opener."""

    def __init__(self, d, buckets=("demo-bucket",), **aoss_cfg):
        self.dir = d
        self.now = [NOW]
        self.mono = [100.0]
        self.cfg = ConfigStore(os.path.join(d, "config.json"))
        settings = {"enabled": True, "buckets": list(buckets)}
        settings.update(aoss_cfg)
        self.cfg.update({"aoss": settings})
        self.store = Store(os.path.join(d, "panel.db"))
        self.cred_path = os.path.join(d, aoss.CREDENTIALS_FILE)
        self.latency = 0.0  # seconds a request takes
        self.responder = lambda req: (200, page_xml([("a/1", 10), ("b/2", 5)]))
        self.opener = FakeOpener(self.answer)
        self.scans = []
        self.scanner = self.make()

    def answer(self, req):
        self.pass_time(self.latency)
        return self.responder(req)

    def pass_time(self, seconds):
        self.now[0] += seconds
        self.mono[0] += seconds

    def make(self, **kwargs):
        return aoss.AossScanner(self.cfg, self.store, data_dir=self.dir, clock=lambda: self.now[0],
                                monotonic=lambda: self.mono[0], opener=self.opener,
                                on_scan=lambda: self.scans.append(self.now[0]), **kwargs)

    def due(self, scanner=None):
        s = scanner or self.scanner
        cfg = self.cfg.get()
        state = s._load(force=True)
        return [b for b in cfg["aoss"]["buckets"] if s._due_at(cfg, b, state) <= self.now[0]]

    def close(self):
        self.store.close()


class ScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = ScannerEnv(self.tmp.name, buckets=("demo-bucket", "demo-bucket/a/"))
        aoss.write_credentials(self.env.cred_path, "default", AKID, SECRET)

    def tearDown(self):
        self.env.close()
        self.tmp.cleanup()

    def test_scan_records_results_samples_and_requests(self):
        env = self.env
        self.assertEqual(env.due(), ["demo-bucket", "demo-bucket/a/"])
        out = env.scanner.run_scan()
        self.assertEqual(set(out), {"demo-bucket", "demo-bucket/a/"})
        self.assertEqual(env.scans, [NOW])
        st = env.scanner.status(env.cfg.get(), NOW)
        b = st["buckets"][0]
        self.assertEqual((b["state"], b["scan"]["total_bytes"], b["scan"]["objects"]), ("ok", 15, 2))
        self.assertEqual([f["name"] for f in b["scan"]["folders"]], ["a/", "b/"])
        self.assertEqual(st["buckets"][1]["prefix"], "a/")
        prefixes = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r.full_url).query)).get("prefix")
                    for r in env.opener.requests]
        self.assertEqual(prefixes, [None, "a/"])
        self.assertEqual(st["requests_month"]["requests"], 2)
        self.assertEqual(len(env.store.aoss_samples_since(0)), 2)
        self.assertEqual(st["credentials"]["exists"], True)
        if os.name == "posix":
            self.assertTrue(st["credentials"]["private"])
        self.assertEqual(env.due(), [])
        self.assertEqual(st["next_scan_at"], NOW + 1800)

    def test_interval_survives_a_restart(self):
        env = self.env
        env.scanner.run_scan()
        env.now[0] += 1799
        other = env.make()
        self.assertEqual(env.due(other), [])
        self.assertEqual(other.status(env.cfg.get(), env.now[0])["buckets"][0]["state"], "ok")
        env.now[0] += 1
        self.assertEqual(env.due(other), ["demo-bucket", "demo-bucket/a/"])

    def test_settings_change_makes_buckets_due(self):
        env = self.env
        env.scanner.run_scan()
        env.cfg.update({"aoss": {"region": "cn-sh-01a"}})
        self.assertEqual(env.due(), ["demo-bucket", "demo-bucket/a/"])
        env.scanner.run_scan()
        env.cfg.update({"aoss": {"buckets": ["demo-bucket", "new-bucket"]}})
        self.assertEqual(env.due(), ["new-bucket"])

    def test_failure_keeps_the_last_good_scan(self):
        env = self.env
        env.scanner.run_scan()
        env.now[0] += 1800
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        b = env.scanner.status(env.cfg.get(), env.now[0])["buckets"][0]
        self.assertEqual(b["state"], "error")
        self.assertEqual(b["error"]["kind"], "denied")
        self.assertIn("回答是 AccessDenied。", b["error"]["hint"])
        self.assertEqual(b["scan"]["total_bytes"], 15)
        self.assertEqual(b["scan"]["finished_at"], NOW)
        self.assertEqual(env.due(), [])  # a refusal is retried at the next interval, not sooner

    def test_new_credentials_are_picked_up_at_once(self):
        env = self.env
        os.remove(env.cred_path)
        env.scanner.run_scan()
        st = env.scanner.status(env.cfg.get(), NOW)
        self.assertEqual(st["buckets"][0]["error"]["kind"], "no_credentials")
        self.assertEqual(env.opener.requests, [])  # nothing was sent without a key
        self.assertFalse(st["credentials"]["exists"])
        self.assertEqual(env.due(), [])
        aoss.write_credentials(env.cred_path, "default", AKID, SECRET)
        self.assertEqual(env.due(), ["demo-bucket", "demo-bucket/a/"])
        env.scanner.run_scan()
        self.assertEqual(env.scanner.status(env.cfg.get(), NOW)["buckets"][0]["state"], "ok")

    def test_growth_from_complete_scans_only(self):
        env = self.env
        for i in range(8):
            env.store.add_aoss_sample(NOW - (8 - i) * 3600, "demo-bucket", 1000 + i * 100, 10, False)
            env.store.add_aoss_sample(NOW - (8 - i) * 3600 + 1, "demo-bucket", 10 ** 9, 10, True)
        env.scanner.run_scan()
        scan = env.scanner.status(env.cfg.get(), NOW)["buckets"][0]["scan"]
        self.assertIsNotNone(scan["growth_bytes_per_day"])
        self.assertLess(scan["growth_bytes_per_day"], 0)  # the last scan saw 15 bytes: usage dropped

    def test_scan_button(self):
        env = self.env
        self.assertEqual(env.scanner.request_scan(), {"ok": True, "started": True, "running": False})
        r = env.scanner.request_scan()
        self.assertEqual(r["reason"], "rate_limited")
        self.assertEqual(r["retry_after"], 61)
        self.assertEqual(env.scanner.status(env.cfg.get(), env.now[0])["manual_ready_at"], env.now[0] + 60)
        env.scanner._tick()  # the pending press scans even though nothing is due yet
        self.assertEqual(len(env.opener.requests), 2)
        env.mono[0] += 60  # the interval counts on the monotonic clock
        self.assertTrue(env.scanner.request_scan()["ok"])
        env.cfg.update({"aoss": {"buckets": []}})
        self.assertEqual(env.scanner.request_scan(), {"ok": False, "reason": "no_buckets"})
        env.cfg.update({"aoss": {"enabled": False}})
        self.assertEqual(env.scanner.request_scan(), {"ok": False, "reason": "disabled"})
        self.assertFalse(env.scanner.status(env.cfg.get(), env.now[0])["enabled"])

    def test_disabled_scanner_sends_nothing(self):
        env = self.env
        env.cfg.update({"aoss": {"enabled": False}})
        env.scanner._tick()
        self.assertIsNone(env.scanner.run_scan())
        self.assertEqual(env.opener.requests, [])
        self.assertEqual(env.scanner.doctor_checks(env.cfg.get()), [])

    def test_doctor(self):
        env = self.env
        env.responder = lambda req: ((200, page_xml([("a", 1)])) if "/a/" not in req.full_url and "prefix=a%2F"
                                     not in req.full_url else (403, error_xml("AccessDenied")))
        items = env.scanner.doctor_checks(env.cfg.get())
        self.assertEqual([i["name"] for i in items], ["AOSS 凭据", "AOSS 存储桶 demo-bucket", "AOSS 存储桶 demo-bucket/a/"])
        self.assertEqual([i["ok"] for i in items], [True, True, False])
        self.assertTrue(items[2]["warn"])
        self.assertEqual(items[2]["detail"], "AOSS 不让列出这个桶，回答是 AccessDenied。可能是学院只允许在平台内网里读，"
                                             "也可能是这个 AccessKey 没有读权限。请问学院的管理员。")
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(env.opener.requests[0].full_url).query))
        self.assertEqual(q["max-keys"], "1")

    def test_stop_during_a_scan_records_nothing(self):
        env = self.env
        env.scanner._stop.set()
        self.assertEqual(env.scanner.run_scan(), {})
        self.assertEqual(env.store.kv_get(aoss.STATE_KEY), None)

    def test_month_counter_rolls_over(self):
        env = self.env
        env.store.kv_set(aoss.REQUESTS_KEY, {"month": "2000-01", "requests": 99})
        env.scanner.run_scan()
        self.assertEqual(env.store.kv_get(aoss.REQUESTS_KEY)["requests"], 2)

    def test_thread_scans_once_and_stops(self):
        env = self.env
        done = threading.Event()
        env.scanner.on_scan = done.set
        env.scanner.start()
        try:
            self.assertTrue(done.wait(10))
        finally:
            env.scanner.stop()
        self.assertEqual(len(env.opener.requests), 2)


def some_objects(n):
    """``{key: size}`` of a bucket: eight top-level folders of different size, and files beside
    them, whose names come before, between and after the folders."""
    share = [f for f in range(8) for _ in range(f + 1)]
    out = {}
    for i in range(n - 2):
        folder = "project-%s/" % "abcdefgh"[share[i % len(share)]]
        out["%srun-%02d/part-%06d.pt" % (folder, i % 40, i)] = 1000 + i % 977
    out["index.json"], out["zz-notes.txt"] = 7, 11
    return out


def sums(objects):
    """``{folder: (bytes, objects)}`` of ``{key: size}``, worked out the plain way."""
    out = {}
    for key, size in objects.items():
        folder = key.split("/")[0] + "/" if "/" in key else ""
        b, o = out.get(folder, (0, 0))
        out[folder] = (b + size, o + 1)
    return out


class FakeBucket:
    """Lists a bucket as S3 does: keys in ascending order, a page of 1000 at a time, going on
    after a token or a key. Objects can come and go between two requests."""

    def __init__(self, objects, clock=lambda: NOW):
        self.objects = dict(objects)
        self.keys = sorted(self.objects)
        self.clock = clock
        self.token_life = None  # seconds a token is good for; None: for ever
        self.forgets = False  # an old token is not refused: it leads to the first page again
        self.start_after = True  # whether the server knows that parameter
        self.repeats = False  # whether a page begins with the last key of the one before
        self.trouble = {}  # {number of the request, from 1: (status, body), or an exception to raise}
        self.asked = []  # where each request went on: after which key, "" for the first page
        self.refused = 0  # requests with an expired token

    def put(self, key, size):
        if key not in self.objects:
            bisect.insort(self.keys, key)
        self.objects[key] = size

    def delete(self, key):
        del self.objects[key]
        self.keys.remove(key)

    def first(self, n):
        """The objects of the first ``n`` keys."""
        return {k: self.objects[k] for k in self.keys[:n]}

    def __call__(self, req):
        q = query_of(req)
        after = q.get("start-after", "") if self.start_after else ""
        if "continuation-token" in q:
            issued, after = json.loads(base64.b64decode(q["continuation-token"]).decode("utf-8"))
            if self.token_life is not None and self.clock() - issued > self.token_life:
                if not self.forgets:
                    self.refused += 1
                    return 400, error_xml("InvalidArgument")
                after = ""
        self.asked.append(after)
        trouble = self.trouble.get(len(self.asked))
        if isinstance(trouble, Exception):
            raise trouble
        if trouble:
            return trouble
        prefix = q.get("prefix", "")
        i = bisect.bisect_left(self.keys, after) if self.repeats else bisect.bisect_right(self.keys, after)
        i = max(i, bisect.bisect_left(self.keys, prefix))
        keys = [k for k in self.keys[i:i + int(q["max-keys"]) + 1] if k.startswith(prefix)]
        page, more = keys[:int(q["max-keys"])], len(keys) > int(q["max-keys"])
        token = json.dumps([self.clock(), page[-1]]) if more else ""
        return 200, page_xml([(k, self.objects[k]) for k in page], truncated=more,
                             token=base64.b64encode(token.encode("utf-8")).decode("ascii"))


class PassTests(unittest.TestCase):
    """Buckets that take several rounds: a pass goes on where it stopped, and the numbers shown
    are those of the last complete one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = None

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def stop(self):
        if self.env is not None:
            self.env.close()

    def start(self, objects, buckets=("demo-bucket",), max_pages=2):
        """A new scanner on a bucket with ``objects`` (their number, or a dict)."""
        self.stop()
        self.env = env = ScannerEnv(tempfile.mkdtemp(dir=self.tmp.name), buckets=buckets, max_pages=max_pages)
        self.write_key("default", AKID)
        env.latency = 0.5
        env.responder = bucket = FakeBucket(objects if isinstance(objects, dict) else some_objects(objects),
                                            lambda: env.now[0])
        return env, bucket

    def write_key(self, profile, key_id):
        """A new version of the key file, written now by the fake clock."""
        aoss.write_credentials(self.env.cred_path, profile, key_id, SECRET)
        t = int(self.env.now[0] * 1e9)
        os.utime(self.env.cred_path, ns=(t, t))

    def signers(self):
        """The AccessKey IDs that signed the requests so far."""
        return [r.get_header("Authorization").split("Credential=")[1].split("/")[0] for r in self.env.opener.requests]

    def view(self, i=0, scanner=None):
        return (scanner or self.env.scanner).status(self.env.cfg.get(), self.env.now[0])["buckets"][i]

    def history(self, spec="demo-bucket"):
        return self.env.scanner.history(self.env.cfg.get(), 0)[spec]

    def tick_for(self, seconds, scanners=None, rewrite=None):
        """Let the scheduler look every TICK seconds, for ``seconds``; returns ``[start, end,
        requests]`` of the rounds it ran."""
        env, rounds = self.env, []
        until = env.now[0] + seconds
        while env.now[0] < until:
            for scanner in scanners or [env.scanner]:
                sent, t = len(env.opener.requests), env.now[0]
                scanner._tick()
                if len(env.opener.requests) > sent:
                    rounds.append([t, env.now[0], len(env.opener.requests) - sent])
            if rewrite is not None:
                rewrite()
            env.pass_time(aoss.TICK)
        return rounds

    def assertComplete(self, b, objects):
        """The bucket view ``b`` shows exactly ``objects``, and nothing of it is a lower bound."""
        scan = b["scan"]
        self.assertEqual((scan["total_bytes"], scan["objects"], scan["truncated"]),
                         (sum(objects.values()), len(objects), False))
        self.assertEqual({f["name"]: (f["bytes"], f["objects"]) for f in scan["folders"]}, sums(objects))
        self.assertFalse(any(f["truncated"] for f in scan["folders"]))
        self.assertEqual(scan["folders_total"], len(sums(objects)))

    def assertLowerBounds(self, b, objects):
        """The bucket view ``b`` shows ``objects`` as what has been listed so far. Folders the pass
        has left behind are complete, the one it is in and the files beside them are not."""
        scan = b["scan"]
        self.assertEqual((scan["total_bytes"], scan["objects"], scan["truncated"]),
                         (sum(objects.values()), len(objects), True))
        self.assertEqual({f["name"]: (f["bytes"], f["objects"]) for f in scan["folders"]}, sums(objects))
        reached = max(objects).split("/")[0] + "/"
        self.assertEqual({f["name"] for f in scan["folders"] if f["truncated"]}, {"", reached})
        self.assertIsNone(scan["growth_bytes_per_day"])

    def test_large_bucket_is_listed_in_rounds(self):
        env, bucket = self.start(65000, max_pages=20)
        ends = []
        for listed, folder in ((20000, "project-e/"), (40000, "project-g/"), (60000, "project-h/")):
            (start, end, sent), = self.tick_for(10)
            self.assertEqual((sent, end - start), (20, 10.0))  # never more than max_pages
            if ends:
                self.assertTrue(aoss.ROUND_PAUSE <= start - ends[-1] <= aoss.ROUND_PAUSE + aoss.TICK)
            ends.append(end)
            b = self.view()
            self.assertEqual((b["state"], b["next_at"], b["stale"]), ("ok", end + aoss.ROUND_PAUSE, False))
            self.assertLowerBounds(b, bucket.first(listed))
            self.assertEqual(b["pass"], {
                "started_at": NOW, "updated_at": end, "rounds": listed // 20000, "pages": listed // 1000,
                "requests": listed // 1000, "objects": listed, "bytes": b["scan"]["total_bytes"], "at": folder,
                "progress": None})
            self.assertEqual(self.history(), [])
            self.assertEqual(self.tick_for(aoss.ROUND_PAUSE - 10), [])  # a pause before the next round
        (start, end, sent), = self.tick_for(20)
        self.assertEqual(sent, 5)
        b = self.view()
        self.assertComplete(b, bucket.objects)
        self.assertEqual((b["state"], b["pass"], b["last_requests"]), ("ok", None, 5))
        self.assertEqual((b["scan"]["rounds"], b["scan"]["pages"], b["scan"]["requests"], b["scan"]["duration_s"]),
                         (4, 65, 65, 32.5))
        self.assertEqual((b["scan"]["started_at"], b["scan"]["finished_at"]), (NOW, end))
        self.assertEqual(len(bucket.asked), len(set(bucket.asked)))  # no page twice
        self.assertEqual(self.history(), [{"t": NOW, "bytes": sum(bucket.objects.values()), "objects": 65000,
                                           "truncated": False}])
        self.assertEqual(env.store.kv_get(aoss.REQUESTS_KEY)["requests"], 65)
        # 65 pages are more than 20 per interval allow, so the next pass comes later.
        self.assertEqual((b["every_seconds"], b["next_at"]), (65 * 90, NOW + 65 * 90))
        self.assertEqual(self.tick_for(NOW + 65 * 90 - 10 - env.now[0]), [])
        self.assertEqual(self.tick_for(20)[0][2], 20)
        self.assertEqual(bucket.asked[65], "")

    def test_numbers_stand_still_while_the_next_pass_runs(self):
        env, bucket = self.start(5000)
        self.tick_for(300)
        first, objects = self.view()["scan"], dict(bucket.objects)
        self.assertComplete(self.view(), objects)
        self.assertIsNone(first["growth_bytes_per_day"])
        env.pass_time(6 * 3600)
        for key in bucket.keys[:300]:  # the bucket changes: files go in one folder, and come in another
            bucket.delete(key)
        for i in range(1500):
            bucket.put("project-h/new/%05d" % i, 10 ** 6)
        for progress, listed in ((0.4, 2000), (0.8, 4000), (0.99, 6000)):
            self.assertEqual(self.tick_for(10)[0][2], 2)
            b = self.view()
            self.assertEqual((b["scan"], b["state"]), (first, "ok"))
            self.assertEqual((b["pass"]["progress"], b["pass"]["at"]),
                             (progress, bucket.keys[listed - 1].split("/")[0] + "/"))
            self.assertEqual(len(self.history()), 1)
            self.assertEqual(self.tick_for(aoss.ROUND_PAUSE - 10), [])
        self.assertEqual(self.tick_for(10)[0][2], 1)
        b = self.view()
        self.assertComplete(b, bucket.objects)
        self.assertIsNone(b["pass"])
        old, new = self.history()
        self.assertEqual((new["t"], new["bytes"] - old["bytes"]),
                         (b["scan"]["started_at"], sum(bucket.objects.values()) - sum(objects.values())))
        per_day = (new["bytes"] - old["bytes"]) / (new["t"] - old["t"]) * 86400
        self.assertAlmostEqual(b["scan"]["growth_bytes_per_day"], per_day, delta=1)

    def test_objects_that_come_and_go_between_two_rounds(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        listed = bucket.first(2000)
        last = max(listed)
        self.assertLowerBounds(self.view(), listed)
        # Before the position: too late for this pass, also when it is the very key it stopped at.
        bucket.delete(last)
        bucket.delete(bucket.keys[0])
        bucket.put("project-a/late", 10 ** 9)
        # After it: as the bucket is now.
        behind = [k for k in bucket.keys if k > last]
        for key in behind[:700]:
            bucket.delete(key)
        bucket.put(last + "-next", 5)
        bucket.put("project-z/new", 6)
        self.tick_for(200)
        expected = dict(listed)
        expected.update({k: v for k, v in bucket.objects.items() if k > last})
        self.assertEqual(len(expected), 5000 - 700 + 2)
        self.assertComplete(self.view(), expected)
        env.pass_time(3600)
        self.tick_for(200)  # the next pass has it all right
        self.assertComplete(self.view(), bucket.objects)

    def test_expired_token_goes_on_after_the_last_key(self):
        env, bucket = self.start(9000, max_pages=3)
        bucket.token_life = 30  # shorter than the pause between two rounds
        rounds = self.tick_for(400)
        self.assertComplete(self.view(), bucket.objects)
        self.assertEqual([r[2] for r in rounds], [3, 3, 3, 3])  # the refused request counts
        self.assertEqual(bucket.refused, 3)
        self.assertEqual(len(bucket.asked), len(set(bucket.asked)))
        self.assertEqual(self.view()["scan"]["requests"], 12)
        bucket.delete(bucket.keys[2999])  # a key it goes on after may be gone
        env.pass_time(3600)
        self.tick_for(400)
        self.assertComplete(self.view(), bucket.objects)

    def test_forgotten_token_goes_on_after_the_last_key(self):
        env, bucket = self.start(9000, max_pages=3)
        bucket.token_life, bucket.forgets = 30, True
        self.tick_for(400)
        self.assertEqual(bucket.asked.count(""), 4)  # three times it began again: not added twice
        self.assertComplete(self.view(), bucket.objects)

    def test_listing_that_cannot_go_on(self):
        env, bucket = self.start(5000)
        bucket.token_life, bucket.start_after = 30, False
        rounds = self.tick_for(1790)
        self.assertEqual([r[2] for r in rounds], [2, 2])  # the second one: refused, then the first page again
        b = self.view()
        self.assertEqual((b["state"], b["error"]["kind"], b["pass"]), ("error", "cut_off", None))
        self.assertIn("一个桶最多列几页", b["error"]["hint"])
        self.assertLowerBounds(b, bucket.first(2000))
        self.assertEqual(self.history(), [{"t": NOW, "bytes": b["scan"]["total_bytes"], "objects": 2000,
                                           "truncated": True}])
        self.assertEqual(b["next_at"], NOW + 1800)  # from the beginning, at the interval
        # Allowed to list it all in one round it gets to the end, and complete numbers stay.
        env.cfg.update({"aoss": {"max_pages": 10}})
        self.tick_for(20)
        self.assertComplete(self.view(), bucket.objects)
        self.assertEqual([p["truncated"] for p in self.history()], [False])
        env.cfg.update({"aoss": {"max_pages": 2}})
        env.pass_time(1800)
        self.tick_for(100)
        b = self.view()
        self.assertEqual((b["error"]["kind"], b["pass"]), ("cut_off", None))
        self.assertComplete(b, bucket.objects)
        self.assertEqual([p["truncated"] for p in self.history()], [False])
        self.assertEqual([p["truncated"] for p in env.store.aoss_samples_since(0)], [True, False])

    def test_error_in_the_middle_of_a_pass(self):
        timeout = urllib.error.URLError(socket.timeout("timed out"))
        for trouble, kind in (((500, error_xml("InternalError")), "server"), (timeout, "timeout"),
                              ((503, error_xml("SlowDown")), "rate_limited")):
            with self.subTest(kind=kind):
                env, bucket = self.start(9000, max_pages=3)
                bucket.trouble = {5: trouble}  # the second page of the second round
                rounds = self.tick_for(100)
                self.assertEqual([r[2] for r in rounds], [3, 2])
                b = self.view()
                self.assertEqual((b["state"], b["error"]["kind"]), ("error", kind))
                self.assertLowerBounds(b, bucket.first(4000))  # the page before the error counts
                self.assertEqual((b["pass"]["pages"], b["pass"]["requests"], b["pass"]["rounds"]), (4, 5, 2))
                self.assertEqual(b["next_at"], rounds[1][0] + 1800)  # as after every error
                self.assertEqual(self.tick_for(rounds[1][0] + 1790 - env.now[0]), [])
                self.assertEqual([r[2] for r in self.tick_for(100)], [3, 2])
                b = self.view()
                self.assertEqual((b["state"], b["error"], b["pass"]), ("ok", None, None))
                self.assertComplete(b, bucket.objects)
                again = [k for k in set(bucket.asked) if bucket.asked.count(k) > 1]
                self.assertEqual(again, [bucket.keys[3999]])  # only the page that failed
                # In a later pass the complete numbers stay, and the pass stays too.
                env.pass_time(3600)
                bucket.trouble = {len(bucket.asked) + 1: trouble}
                self.tick_for(10)
                b = self.view()
                self.assertEqual((b["state"], b["pass"]), ("error", None))  # it listed nothing yet
                self.assertComplete(b, bucket.objects)
                bucket.trouble = {len(bucket.asked) + 2: trouble}
                self.tick_for(1800)
                b = self.view()
                self.assertEqual((b["state"], b["pass"]["pages"], b["pass"]["progress"]), ("error", 1, 0.111))
                self.assertComplete(b, bucket.objects)

    def test_refused_in_the_middle_of_a_pass(self):
        env, bucket = self.start(9000, max_pages=3)
        self.tick_for(10)
        bucket.trouble = dict.fromkeys(range(4, 7), (403, error_xml("AccessDenied")))
        start, _, sent = self.tick_for(70)[0]
        b = self.view()
        self.assertEqual((sent, b["error"]["kind"], b["pass"]["pages"], b["next_at"]), (1, "denied", 3, start + 1800))
        # The file is written again with the same key: that cures nothing, so it waits.
        self.write_key("work", "AKIDWORK")
        self.assertEqual(self.tick_for(600), [])
        # Another key does, and it may belong to another account: from the beginning.
        self.write_key("default", "AKIDOTHER")
        bucket.trouble = {}
        self.tick_for(10)
        self.assertEqual((self.signers()[4:], bucket.asked[4:]),
                         (["AKIDOTHER"] * 3, ["", bucket.keys[999], bucket.keys[1999]]))
        self.assertLowerBounds(self.view(), bucket.first(3000))

    def test_scan_now_goes_on_with_the_pass(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        env.pass_time(5)
        self.assertEqual(env.scanner.request_scan(), {"ok": True, "started": True, "running": False})
        env.scanner._tick()  # at once, not after the pause
        self.assertEqual(bucket.asked, ["", bucket.keys[999], bucket.keys[1999], bucket.keys[2999]])
        self.assertEqual(self.view()["pass"]["rounds"], 2)
        self.assertEqual(env.scanner.request_scan()["reason"], "rate_limited")
        self.tick_for(100)
        self.assertComplete(self.view(), bucket.objects)
        # Nothing is under way now: a new pass, long before the interval is up.
        self.assertTrue(env.scanner.request_scan()["started"])
        env.scanner._tick()
        self.assertEqual(bucket.asked[5:], ["", bucket.keys[999]])
        self.assertEqual(self.view()["pass"]["progress"], 0.4)
        self.assertComplete(self.view(), bucket.objects)
        # Also after an error: it does not wait for the interval, and does not begin again.
        bucket.trouble = {8: (500, b"")}
        self.tick_for(80)
        self.assertEqual(self.view()["state"], "error")
        self.assertTrue(env.scanner.request_scan()["started"])
        env.scanner._tick()
        self.assertEqual(bucket.asked[7:], [bucket.keys[1999], bucket.keys[1999], bucket.keys[2999]])
        self.assertEqual(self.view()["state"], "ok")

    def test_changed_bucket_list(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        env.cfg.update({"aoss": {"buckets": ["demo-archive", "demo-bucket", "demo-bucket/project-h/"]}})
        self.tick_for(40)  # the new ones at once; the pass of the first one keeps its pause
        self.assertEqual([self.view(i)["state"] for i in range(3)], ["ok"] * 3)
        self.assertEqual([self.view(i)["pass"]["pages"] if self.view(i)["pass"] else 0 for i in range(3)], [2, 2, 0])
        folder = {k: v for k, v in bucket.objects.items() if k.startswith("project-h/")}
        self.assertEqual(self.view(2)["scan"]["objects"], len(folder))
        self.assertEqual(sum(f["bytes"] for f in self.view(2)["scan"]["folders"]), sum(folder.values()))
        self.assertTrue(all(f["name"].startswith("run-") for f in self.view(2)["scan"]["folders"]))
        # Taken out in the middle of its pass and put back an hour later: it goes on.
        env.cfg.update({"aoss": {"buckets": ["demo-archive"]}})
        self.tick_for(300)
        self.assertEqual(set(env.scanner.history(env.cfg.get(), 0)), {"demo-archive"})
        env.pass_time(3600)
        env.cfg.update({"aoss": {"buckets": ["demo-bucket"]}})
        self.assertLowerBounds(self.view(), bucket.first(2000))
        asked = len(bucket.asked)
        self.tick_for(100)
        self.assertEqual(bucket.asked[asked:], [bucket.keys[i] for i in (1999, 2999, 3999)])
        self.assertComplete(self.view(), bucket.objects)

    def test_changed_account_begins_again(self):
        env, bucket = self.start(5000)
        self.tick_for(300)
        complete = self.view()["scan"]
        env.pass_time(3600)
        self.tick_for(10)
        self.assertEqual(self.view()["pass"]["pages"], 2)
        # Another key under the same name: what it lists is not added to what the first one listed.
        self.write_key("default", "AKIDOTHER")
        sent = len(env.opener.requests)
        self.tick_for(70)
        self.assertEqual(self.signers()[sent:], ["AKIDOTHER"] * 2)
        self.assertEqual(bucket.asked[sent:], ["", bucket.keys[999]])
        self.assertEqual(self.view()["scan"], complete)  # still the numbers of this bucket
        # The same key in a file that was written again for another profile: it goes on.
        self.write_key("work", "AKIDWORK")
        self.tick_for(70)
        self.assertEqual(self.view()["pass"]["pages"], 4)
        # Another profile: at once, and from the beginning.
        env.cfg.update({"aoss": {"profile": "work"}})
        self.assertEqual((self.view()["pass"], self.view()["next_at"]), (None, env.now[0]))
        sent = len(env.opener.requests)
        self.tick_for(10)
        self.assertEqual((self.signers()[sent:], bucket.asked[sent:]), (["AKIDWORK"] * 2, ["", bucket.keys[999]]))
        self.tick_for(200)
        self.assertComplete(self.view(), bucket.objects)
        self.assertEqual(len(self.history()), 2)

    def test_first_pass_of_another_account_or_address(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        self.write_key("work", "AKIDWORK")
        env.cfg.update({"aoss": {"profile": "work"}})
        b = self.view()  # lower bounds of the other account are not shown as this one's
        self.assertEqual((b["state"], b["scan"], b["pass"]), ("pending", None, None))
        self.tick_for(200)
        self.assertComplete(self.view(), bucket.objects)
        # The internal address of the region leads to the same bucket: its numbers stay.
        env.cfg.update({"aoss": {"endpoint": ENDPOINT.replace("aoss.", "aoss-internal.")}})
        self.tick_for(10)
        self.assertEqual((self.view()["pass"]["pages"], self.view()["pass"]["progress"]), (2, 0.4))
        self.assertComplete(self.view(), bucket.objects)
        # Those of another region give way as soon as there are any of this one.
        env.cfg.update({"aoss": {"endpoint": ENDPOINT.replace("cn-sh-01b", "cn-sh-01a")}})
        self.assertComplete(self.view(), bucket.objects)
        self.assertEqual((self.view()["pass"], self.view()["scan"]["endpoint"]), (None, ENDPOINT))
        self.tick_for(10)
        self.assertLowerBounds(self.view(), bucket.first(2000))
        self.assertEqual(self.view()["pass"]["progress"], None)

    def test_restart_goes_on_where_it_stopped(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        env.scanner = env.make()
        self.assertLowerBounds(self.view(), bucket.first(2000))
        self.assertEqual(self.tick_for(50), [])
        self.write_key("work", "AKIDWORK")  # the running panel sees that its own key is still the same
        self.tick_for(30)
        env.scanner = env.make()
        self.tick_for(100)
        self.assertEqual(bucket.asked, [""] + [bucket.keys[i] for i in (999, 1999, 2999, 3999)])
        self.assertComplete(self.view(), bucket.objects)
        # The key file was written while the panel was closed: nobody knows whether it is the
        # same account, so the pass begins again.
        env.pass_time(3600)
        self.tick_for(10)
        self.write_key("work", "AKIDWORK")
        env.scanner = env.make()
        asked = len(bucket.asked)
        self.tick_for(80)
        self.assertEqual(bucket.asked[asked:], ["", bucket.keys[999]])

    def test_quitting_in_the_middle_of_a_round(self):
        env, bucket = self.start(9000, max_pages=5)
        real = env.responder

        def quit_at_the_third(req):
            if len(bucket.asked) == 2:
                env.scanner._stop.set()
            return real(req)
        env.responder = quit_at_the_third
        self.assertEqual(env.scanner.run_scan(), {"demo-bucket": None})
        rec = env.store.kv_get(aoss.STATE_KEY)["demo-bucket"]
        self.assertEqual((set(rec), rec["pass"]["pages"]), ({"pass"}, 3))  # what it had listed is kept
        env.responder = real
        env.scanner = env.make()
        self.assertLowerBounds(self.view(), bucket.first(3000))
        self.assertEqual(env.due(), ["demo-bucket"])
        self.tick_for(100)
        self.assertEqual(bucket.asked, [""] + [bucket.keys[1000 * i - 1] for i in range(1, 9)])
        self.assertComplete(self.view(), bucket.objects)
        self.assertEqual(env.store.kv_get(aoss.REQUESTS_KEY)["requests"], 9)

    def test_two_copies_share_a_pass(self):
        # The desktop app and `top` on one data directory, while a tool keeps writing another
        # profile into the key file: they take turns, and no page is listed twice.
        env, bucket = self.start(20000)
        copies = [env.scanner, env.make()]
        rounds = []
        for i in range(12):
            rounds += self.tick_for(aoss.ROUND_PAUSE, copies[::(1, -1)[i % 2]],
                                    lambda: self.write_key("work", "AKIDWORK"))
        self.assertEqual([r[2] for r in rounds], [2] * 10)
        self.assertEqual(len(bucket.asked), len(set(bucket.asked)))
        for scanner in copies:
            self.assertComplete(self.view(scanner=scanner), bucket.objects)
            self.assertGreater(len(scanner._pass_keys), 0)  # each of them had its turns
        self.assertEqual(len(self.history()), 1)

    def test_two_copies_with_other_settings_do_not_take_turns(self):
        # The profile was changed in the app while `top` still runs with the old settings.
        env, bucket = self.start(900)
        self.write_key("work", "AKIDWORK")
        top = env.make()
        top.cfg_store = ConfigStore(os.path.join(self.tmp.name, "top.json"))
        top.cfg_store.update({"aoss": {"enabled": True, "buckets": ["demo-bucket"], "profile": "work"}})
        env.latency = 0.1
        self.assertEqual(len(self.tick_for(7200, [env.scanner, top])), 2 * 4)  # each at its interval
        # A change of the settings in this process still counts at once, also back to old ones.
        for profile, key in (("work", "AKIDWORK"), ("default", AKID)):
            env.cfg.update({"aoss": {"profile": profile}})
            self.assertEqual(len(self.tick_for(30)), 1)
            self.assertEqual(self.signers()[-1], key)

    def test_a_bucket_another_copy_takes_meanwhile(self):
        env, bucket = self.start(900, buckets=("demo-bucket", "other-bucket"))
        cfg = env.cfg.get()

        def taken(**rec):
            """What the other copy writes about the second bucket while this one lists the first."""
            def respond(req):
                if "//demo-bucket." in req.full_url:
                    env.scanner._update("other-bucket", lambda r: r.update(rec))
                hosts.append(req.full_url.split("//")[1].split(".")[0])
                return bucket(req)
            hosts = []
            env.responder = respond
            return hosts
        mark = {"started_at": NOW, "pid": os.getppid(), "host": aoss.HOST_ID}
        hosts = taken(running=mark)
        env.scanner._tick()
        self.assertEqual(hosts, ["demo-bucket"])
        self.assertTrue(self.view(1)["elsewhere"])
        self.assertTrue(env.scanner.request_scan()["started"])
        env.scanner._tick()
        self.assertEqual(hosts, ["demo-bucket"] * 2)  # nor does "scan now" list it a second time
        env.pass_time(aoss.RUNNING_GRACE)
        hosts = taken(running=None, attempt={"started_at": env.now[0], "conn": env.scanner._conn(cfg)})
        env.scanner._tick()
        self.assertEqual(hosts, ["demo-bucket"])  # it has just been done
        hosts = taken()
        env.scanner.run_scan()
        self.assertEqual(hosts, ["demo-bucket", "other-bucket"])

    def test_a_pass_that_lay_still_begins_again(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        env.pass_time(aoss.PASS_KEEP - 100)
        self.tick_for(10)
        self.assertEqual(bucket.asked[2:], [bucket.keys[1999], bucket.keys[2999]])
        env.pass_time(aoss.PASS_KEEP)
        self.assertTrue(self.view()["stale"])
        self.tick_for(10)
        self.assertEqual(bucket.asked[4:], ["", bucket.keys[999]])
        # A failed round of the longest interval does not end a pass.
        self.assertGreater(aoss.PASS_KEEP, config_mod._AOSS_INT_RANGES["poll_seconds"][1])

    def test_clock_set_back_in_the_middle_of_a_pass(self):
        env, bucket = self.start(5000)
        env.now[0] += 86400  # this computer's clock is a day ahead
        self.tick_for(10)
        env.now[0] -= 86400
        self.assertEqual(self.view()["next_at"], env.now[0])
        self.tick_for(100)
        self.assertEqual(bucket.asked, [""] + [bucket.keys[i] for i in (999, 1999, 2999, 3999)])
        self.assertComplete(self.view(), bucket.objects)
        # The next pass counts from the round that ran on the right clock, and so does the point.
        self.assertTrue(env.now[0] < self.view()["next_at"] < env.now[0] + 1800)
        self.assertTrue(NOW < self.history()[0]["t"] == self.view()["scan"]["started_at"] < env.now[0])

    def test_one_folder_of_a_bucket_in_rounds(self):
        env, bucket = self.start(18000, buckets=("demo-bucket/project-h/",), max_pages=1)
        folder = {k: v for k, v in bucket.objects.items() if k.startswith("project-h/")}
        self.tick_for(10)
        b = self.view()
        reached = sorted(folder)[999].split("/")[1] + "/"
        self.assertEqual((b["scan"]["objects"], b["pass"]["at"]), (1000, reached))
        self.assertEqual([f["name"] for f in b["scan"]["folders"] if f["truncated"]], [reached])
        self.tick_for(400)
        scan = self.view()["scan"]
        self.assertEqual((scan["objects"], scan["total_bytes"], scan["truncated"], scan["pages"]),
                         (len(folder), sum(folder.values()), False, 4))
        self.assertEqual((len(scan["folders"]), bucket.asked[0]), (40, ""))

    def test_folders_beyond_the_limit(self):
        # Many more top-level folders than are shown: the stored pass stays small, the result exact.
        objects = {"%05d/%d" % (i, j): 1 + (i * 7919) % 1009 for i in range(2600) for j in range(1 + i % 3)}
        objects["readme"] = 3
        env, bucket = self.start(objects)
        self.tick_for(10)
        kept = env.store.kv_get(aoss.STATE_KEY)["demo-bucket"]["pass"]
        self.assertLessEqual(len(kept["folders"]), aoss.FOLDER_LIMIT + 2)
        for objects in (bucket.first(2000), bucket.objects):
            scan = self.view()["scan"]
            want = sorted(((-b, -o, name) for name, (b, o) in sums(objects).items()))
            rows = [(-f["bytes"], -f["objects"], f["name"]) for f in scan["folders"]]
            self.assertEqual(rows, want[:aoss.FOLDER_LIMIT])
            rest = want[aoss.FOLDER_LIMIT:]
            self.assertEqual(scan["other"], {"folders": len(rest), "bytes": -sum(w[0] for w in rest),
                                             "objects": -sum(w[1] for w in rest), "truncated": scan["truncated"]})
            self.assertEqual(scan["folders_total"], len(want))
            self.tick_for(200)
        self.assertFalse(scan["truncated"])

    def test_a_page_that_repeats_the_last_key(self):
        env, bucket = self.start(5000)
        bucket.repeats = True
        self.tick_for(400)
        self.assertComplete(self.view(), bucket.objects)
        # Also when there was nothing behind it.
        pages = pager([[("a", 1), ("b", 2)], [("b", 2)]])
        r = listing(aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(pages)), "demo-bucket")
        self.assertEqual((r["objects"], r["total_bytes"], r["truncated"]), (2, 3, False))

    def test_round_ends_after_a_while(self):
        env, bucket = self.start(9000, max_pages=1000)
        env.latency = 100.0  # a line on which a page takes this long
        self.assertLess(aoss.ROUND_SECONDS, aoss.RUNNING_GRACE)
        (start, end, sent), = self.tick_for(10)
        self.assertEqual((sent, end - start), (6, 600.0))
        self.assertEqual(self.tick_for(80)[0][2], 3)
        self.assertComplete(self.view(), bucket.objects)

    def test_state_that_cannot_be_saved(self):
        env, bucket = self.start(9000, max_pages=3)
        real = env.store.kv_set

        def full(key, value):
            if key == aoss.STATE_KEY:
                raise OSError("disk full")
            real(key, value)
        with mock.patch.object(env.store, "kv_set", side_effect=full):
            self.tick_for(100)
            self.assertIsNone(env.store.kv_get(aoss.STATE_KEY))
            self.assertEqual(self.view()["pass"]["pages"], 6)  # it goes on all the same
        self.tick_for(100)
        self.assertEqual(len(bucket.asked), 9)
        self.assertComplete(self.view(), bucket.objects)
        env.scanner = env.make()
        self.assertComplete(self.view(), bucket.objects)

    def test_bug_in_the_middle_of_a_page_begins_again(self):
        env, bucket = self.start(5000)
        self.tick_for(10)
        real, seen = aoss.folder_of, []

        def broken(key, prefix=""):
            seen.append(key)
            if len(seen) == 300:
                raise KeyError(key)
            return real(key, prefix)
        env.pass_time(60)
        with mock.patch.object(aoss, "folder_of", side_effect=broken):
            env.scanner.run_scan()  # breaks down in the middle of the third page
        b = self.view()
        self.assertEqual((b["state"], b["error"]["kind"], b["pass"]), ("error", "server", None))
        self.assertEqual(b["next_at"], b["last_attempt_at"] + 1800)
        self.tick_for(2000)
        self.assertComplete(self.view(), bucket.objects)

    def test_small_and_empty_buckets(self):
        env, bucket = self.start({})
        self.tick_for(10)
        b = self.view()
        self.assertComplete(b, {})
        self.assertEqual((b["state"], b["pass"], b["scan"]["rounds"], b["next_at"]), ("ok", None, 1, NOW + 1800))
        for key, size in some_objects(5000).items():
            bucket.put(key, size)
        self.tick_for(1800)
        self.assertIsNone(self.view()["pass"]["progress"])  # nothing to compare with
        self.tick_for(200)
        self.assertComplete(self.view(), bucket.objects)

    def test_shape_for_the_page(self):
        env, bucket = self.start(5000)
        st = env.scanner.status(env.cfg.get(), NOW)
        self.assertEqual((st["round_pause"], st["max_pages"], st["page_keys"]), (60, 2, 1000))
        b = st["buckets"][0]
        self.assertEqual((b["state"], b["scan"], b["pass"], b["next_at"]), ("pending", None, None, NOW))
        self.tick_for(10)
        b = self.view()
        self.assertEqual(set(b), {"spec", "bucket", "prefix", "state", "scanning", "elsewhere", "scan", "pass", "error",
                                  "stale", "last_attempt_at", "last_requests", "every_seconds", "next_at"})
        scan = {"started_at", "finished_at", "duration_s", "requests", "rounds", "pages", "total_bytes", "objects",
                "truncated", "folders", "folders_total", "other", "endpoint", "max_pages", "growth_bytes_per_day"}
        self.assertEqual(set(b["scan"]), scan)
        seen = []

        def look(req):
            seen.append(env.scanner.status(env.cfg.get(), env.now[0]))
            return bucket(req)
        env.responder = look
        self.tick_for(200)
        self.assertEqual(set(self.view()["scan"]), scan)
        during = seen[0]["buckets"][0]
        self.assertEqual((seen[0]["running"], seen[0]["next_scan_at"]), (True, None))
        self.assertEqual((during["state"], during["scanning"], during["next_at"]), ("running", True, None))
        self.assertEqual(during["pass"]["pages"], 2)  # as of the last round
        env.cfg.update({"aoss": {"enabled": False}})
        self.assertIsNone(self.view()["next_at"])

    def test_position_stays_in_the_database(self):
        """The keys a pass keeps to go on are neither on the page nor in the log."""
        records = []
        handler = logging.Handler(level=logging.DEBUG)
        handler.emit = lambda record: records.append(record.getMessage())
        logger = logging.getLogger("scpanel")
        old = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        try:
            env, bucket = self.start(5000)
            results = [env.scanner.run_scan()]
            kept = env.store.kv_get(aoss.STATE_KEY)["demo-bucket"]["pass"]
            self.assertEqual((kept["first"], kept["after"]), (bucket.keys[0], bucket.keys[1999]))
            bucket.token_life, bucket.start_after = 30, False
            env.pass_time(60)
            views = [env.scanner.status(env.cfg.get(), env.now[0]), env.scanner.history(env.cfg.get(), 0)]
            results.append(env.scanner.run_scan())
            self.assertEqual(results[1]["demo-bucket"]["kind"], "cut_off")
            views += [env.scanner.status(env.cfg.get(), env.now[0]), env.scanner.history(env.cfg.get(), 0)]
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old)
        self.assertGreater(len(records), 1)
        for text in (json.dumps(views), json.dumps(results), "\n".join(records)):
            self.assertNotIn(kept["token"], text)
            self.assertNotIn(kept["first"], text)
            self.assertNotIn("run-", text)  # the part of the keys below the top-level folder


class UpgradeTests(unittest.TestCase):
    """The first pass on a database of version 0.4.0, whose scans stopped at max_pages."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = env = ScannerEnv(self.tmp.name, max_pages=3)
        aoss.write_credentials(env.cred_path, "default", AKID, SECRET)
        env.responder = self.bucket = FakeBucket(some_objects(8000), lambda: env.now[0])
        self.listed = self.bucket.first(3000)
        for i in range(20):
            env.store.add_aoss_sample(NOW - 600 - i * 1800, "demo-bucket", 5000 + i, 3000, True)
        # The record as 0.4.0 wrote it.
        env.store.kv_set(aoss.STATE_KEY, {"demo-bucket": {
            "attempt": {"started_at": NOW - 600, "finished_at": NOW - 597, "duration_s": 3.0, "manual": False,
                        "requests": 3, "conn": env.scanner._conn(env.cfg.get()),
                        "cred": env.scanner._cred_sig(env.cfg.get()), "error": None},
            "ok": {"total_bytes": sum(self.listed.values()), "objects": 3000, "truncated": True, "pages": 3,
                   "folders": [{"name": n, "bytes": b, "objects": o} for n, (b, o) in sums(self.listed).items()],
                   "folders_total": len(sums(self.listed)), "other": {"folders": 1, "bytes": 1, "objects": 1},
                   "started_at": NOW - 600, "finished_at": NOW - 597, "duration_s": 3.0, "requests": 3,
                   "endpoint": ENDPOINT, "max_pages": 3, "growth_bytes_per_day": None}}})

    def tearDown(self):
        self.env.close()
        self.tmp.cleanup()

    def test_from_truncated_points_only(self):
        env = self.env

        def look():
            return (env.scanner.status(env.cfg.get(), env.now[0])["buckets"][0],
                    env.scanner.history(env.cfg.get(), 0)["demo-bucket"])
        b, points = look()
        self.assertEqual((b["state"], b["scan"]["objects"], b["scan"]["truncated"], b["scan"]["rounds"], b["pass"]),
                         ("ok", 3000, True, 1, None))
        self.assertTrue(all(f["truncated"] for f in b["scan"]["folders"] + [b["scan"]["other"]]))  # it may be any
        self.assertEqual((len(points), all(p["truncated"] for p in points)), (20, True))
        self.assertEqual(b["next_at"], NOW + 1200)  # at its usual time, not at once
        env.now[0] = b["next_at"]
        env.scanner._tick()
        b, points = look()
        self.assertEqual((b["scan"]["objects"], b["scan"]["truncated"], b["pass"]["pages"]), (3000, True, 3))
        self.assertEqual(sum(f["truncated"] for f in b["scan"]["folders"]), 2)  # now it is known which
        self.assertEqual((len(points), b["pass"]["progress"]), (20, None))
        for objects in (6000, 8000):
            env.pass_time(60)
            env.scanner._tick()
            b, points = look()
            self.assertEqual(b["scan"]["objects"], objects)
        self.assertEqual((b["scan"]["truncated"], b["scan"]["total_bytes"]), (False, sum(self.bucket.objects.values())))
        self.assertEqual(points, [{"t": NOW + 1200, "bytes": b["scan"]["total_bytes"], "objects": 8000,
                                   "truncated": False}])  # the lower bounds are gone
        self.assertIsNone(b["scan"]["growth_bytes_per_day"])
        # Lower bounds a panel of version 0.4.0 adds later are left out as well.
        env.store.add_aoss_sample(env.now[0] + 1, "demo-bucket", 1, 1, True)
        self.assertEqual(look()[1], points)
        self.assertEqual(env.scanner.history(env.cfg.get(), env.now[0])["demo-bucket"], [])
        env.pass_time(7 * 3600)
        self.bucket.put("project-a/new", 7 * 10 ** 9)
        for _ in range(3):
            env.scanner._tick()
            env.pass_time(60)
        b, points = look()
        self.assertEqual(len(points), 2)
        days = (points[1]["t"] - points[0]["t"]) / 86400
        self.assertAlmostEqual(b["scan"]["growth_bytes_per_day"], 7e9 / days, delta=1)

    def test_what_saw_more_is_shown(self):
        env = self.env
        env.cfg.update({"aoss": {"max_pages": 2}})
        env.now[0] = NOW + 1200
        seen = []
        for _ in range(4):
            env.scanner._tick()
            b = env.scanner.status(env.cfg.get(), env.now[0])["buckets"][0]
            seen.append((b["scan"]["objects"], b["scan"]["truncated"]))
            env.pass_time(60)
        self.assertEqual(seen, [(3000, True), (4000, True), (6000, True), (8000, False)])

    def test_small_bucket_stays_complete(self):
        env = self.env
        state = env.store.kv_get(aoss.STATE_KEY)
        state["demo-bucket"]["ok"].update(truncated=False, other=None)
        env.store.kv_set(aoss.STATE_KEY, state)
        b = env.scanner.status(env.cfg.get(), NOW)["buckets"][0]
        self.assertFalse(any(f["truncated"] for f in b["scan"]["folders"]) or b["scan"]["other"] or b["stale"])
        self.assertEqual(b["scan"]["rounds"], 1)
        self.assertEqual(env.scanner.history(env.cfg.get(), 0)["demo-bucket"], [])


class PaceTests(unittest.TestCase):
    """How far apart two passes over a bucket start."""

    def every(self, pages, poll_seconds=1800, max_pages=40):
        return aoss.pass_interval({"poll_seconds": poll_seconds, "max_pages": max_pages}, pages)

    def test_interval_by_size(self):
        self.assertEqual([self.every(n) for n in (0, 1, 13, 40)], [1800] * 4)
        self.assertEqual(self.every(65), 65 * 45)
        self.assertEqual(self.every(1000), 45000)  # a million objects: 12.5 hours

    def test_requests_in_a_month(self):
        month = 30 * 86400
        for max_pages, most in ((40, 57600), (20, 28800)):  # what 0.4.0 used with these settings
            for pages in (1, 10, 39, 41, 65, 1000, 20000):
                self.assertLessEqual(pages * month / self.every(pages, max_pages=max_pages), most + 1)

    def test_other_settings(self):
        self.assertEqual(self.every(13, poll_seconds=300, max_pages=20), 300)
        self.assertEqual(self.every(300, max_pages=1000), 1800)
        self.assertEqual(self.every(1000, poll_seconds=86400), 86400 + 3600)  # once a day, not once in 25 days
        self.assertEqual(self.every(65, max_pages=2), 65 * 90)


class CredentialsFileTests(unittest.TestCase):
    def test_write_keeps_other_profiles_and_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "aoss_credentials")
            aoss.write_credentials(path, "default", AKID, SECRET)
            aoss.write_credentials(path, "work", "AKIDWORK", "s%ecret;#x")
            self.assertEqual(aoss.load_credentials(path).secret, SECRET)
            self.assertEqual(aoss.load_credentials(path, "work").secret, "s%ecret;#x")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertFalse(os.path.exists(path + ".tmp"))
            st = aoss.credentials_status(path)
            self.assertEqual((st["exists"], st["readable"]), (True, True))
            self.assertNotIn(SECRET, json.dumps(st))
            with self.assertRaises(ValueError):
                aoss.write_credentials(path, "default", "has space", SECRET)

    def test_credentials_path(self):
        self.assertEqual(aoss.credentials_path({"aoss": {"credentials_file": ""}}, "/data"),
                         os.path.join("/data", "aoss_credentials"))
        self.assertIsNone(aoss.credentials_path({}, None))
        p = aoss.credentials_path({"aoss": {"credentials_file": "~/keys/aoss"}}, "/data")
        self.assertEqual(p, os.path.abspath(os.path.expanduser("~/keys/aoss")))

    def test_status_of_missing_and_loose_files(self):
        self.assertEqual(aoss.credentials_status(None)["exists"], False)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c")
            self.assertFalse(aoss.credentials_status(path)["exists"])
            with open(path, "w", encoding="utf-8") as f:
                f.write("[default]\n")
            if os.name == "posix":
                os.chmod(path, 0o644)
                self.assertFalse(aoss.credentials_status(path)["private"])


class DemoTests(unittest.TestCase):
    def test_demo_buckets(self):
        opener = demo.FakeAossOpener(clock=lambda: NOW)
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", demo.demo_aoss_credentials(), opener=opener, clock=lambda: NOW)
        r = listing(client, "demo-bucket")
        world = demo.DemoAoss()
        n = world.count("demo-bucket", NOW)
        self.assertEqual((r["objects"], r["truncated"], r["total_bytes"]), (n, False, world.totals("demo-bucket", n)))
        names = {f["name"] for f in r["folders"]}
        self.assertIn("中文 资料/", names)  # URL-encoded in the reply, decoded by the parser
        self.assertIn("", names)
        r = listing(client, "demo-archive")
        self.assertEqual((r["objects"], r["truncated"]), (20000, True))
        r = listing(client, "demo-bucket", "datasets/")
        self.assertTrue(r["objects"] > 0 and all(f["name"].startswith("run-") for f in r["folders"]))
        for bucket, kind in (("demo-locked", "denied"), ("no-such-bucket", "no_bucket")):
            with self.assertRaises(aoss.AossError) as ctx:
                client.list_page(bucket)
            self.assertEqual(ctx.exception.kind, kind)
        wrong = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=opener)
        with self.assertRaises(aoss.AossError) as ctx:
            wrong.list_page("demo-bucket")
        self.assertEqual(ctx.exception.kind, "invalid_key")

    def test_seed_history(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(os.path.join(d, "panel.db"))
            try:
                self.assertEqual(demo.seed_aoss_history(store, NOW), 7 * 48 * 2)
                self.assertEqual(demo.seed_aoss_history(store, NOW), 0)
                # Totals of complete passes, for the bucket that takes several rounds as well.
                world, archive = demo.DemoAoss(), store.aoss_samples_since(0, "demo-archive")
                self.assertFalse(any(s["truncated"] for s in store.aoss_samples_since(0)))
                self.assertEqual([s["objects"] for s in archive], [world.count("demo-archive", s["t"]) for s in archive])
            finally:
                store.close()

    def test_rounds_in_the_demo(self):
        """What a visitor of the demo sees: one bucket complete at once, a larger one after a few
        rounds. Its keys come in no order, so a pass goes on with the token alone."""
        with tempfile.TemporaryDirectory() as d:
            env = ScannerEnv(d, buckets=("demo-bucket", "demo-archive", "demo-locked"))
            env.opener = demo.FakeAossOpener(clock=lambda: env.now[0])
            env.scanner = scanner = env.make(credentials=demo.demo_aoss_credentials, demo=True)
            world = demo.DemoAoss()
            try:
                views = []
                while not views or views[-1][1]["pass"]:
                    scanner._tick()
                    views.append(scanner.status(env.cfg.get(), env.now[0])["buckets"])
                    env.pass_time(aoss.ROUND_PAUSE)
                small, large, locked = views[0]
                self.assertEqual([b["state"] for b in views[0]], ["ok", "ok", "error"])
                self.assertEqual((small["scan"]["truncated"], small["pass"], locked["scan"]), (False, None, None))
                self.assertEqual((large["scan"]["truncated"], large["scan"]["objects"], large["pass"]["at"]),
                                 (True, 1000 * env.cfg.get()["aoss"]["max_pages"], None))
                self.assertTrue(all(f["truncated"] for f in large["scan"]["folders"]))
                scan = views[-1][1]["scan"]
                self.assertIn(len(views), (2, 3))
                self.assertEqual((scan["truncated"], scan["rounds"]), (False, len(views)))
                self.assertEqual(scan["total_bytes"], world.totals("demo-archive", scan["objects"]))
                self.assertTrue(41000 <= scan["objects"] < 50000)
            finally:
                env.close()



def exited_pid():
    """The process id of a child that has already exited (and been reaped)."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


class FakeKernel32:
    def __init__(self, handle=42, exit_code=aoss.STILL_ACTIVE, query_ok=True):
        self.handle, self.exit_code, self.query_ok = handle, exit_code, query_ok
        self.calls = []

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("OpenProcess", access, inherit, pid))
        return self.handle

    def GetExitCodeProcess(self, handle, ref):
        self.calls.append(("GetExitCodeProcess", handle))
        ref._obj.value = self.exit_code
        return 1 if self.query_ok else 0

    def CloseHandle(self, handle):
        self.calls.append(("CloseHandle", handle))
        return 1


class RunningMarkTests(unittest.TestCase):
    """A ``running`` mark left behind by a panel that is gone does not block scans."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = ScannerEnv(self.tmp.name)
        aoss.write_credentials(self.env.cred_path, "default", AKID, SECRET)

    def tearDown(self):
        self.env.close()
        self.tmp.cleanup()

    def mark(self, **running):
        rec = {"started_at": NOW - 60, "host": aoss.HOST_ID}
        rec.update(running)
        rec = {k: v for k, v in rec.items() if v is not None}
        self.env.store.kv_set(aoss.STATE_KEY, {"demo-bucket": {"running": rec}})
        scanner = self.env.make()  # a panel started after the one that wrote the mark
        bucket = scanner.status(self.env.cfg.get(), NOW)["buckets"][0]
        return scanner, bucket

    def test_marks_of_ended_processes_are_ignored(self):
        for pid in (exited_pid(), None, 0, "1"):
            scanner, b = self.mark(pid=pid)
            self.assertEqual((b["state"], b["elsewhere"]), ("pending", False), pid)
            self.assertEqual(self.env.due(scanner), ["demo-bucket"], pid)

    def test_own_mark_counts_only_while_scanning(self):
        scanner, b = self.mark(pid=os.getpid())
        self.assertEqual((b["state"], b["elsewhere"]), ("pending", False))
        self.assertEqual(self.env.due(scanner), ["demo-bucket"])

    def test_live_process_and_other_computers_are_honoured(self):
        for pid, host in ((os.getppid(), aoss.HOST_ID), (exited_pid(), "0123456789abcdef")):
            scanner, b = self.mark(pid=pid, host=host)
            self.assertEqual((b["state"], b["elsewhere"]), ("running", True), host)
            self.assertEqual(self.env.due(scanner), [], host)
            st = scanner.status(self.env.cfg.get(), NOW)
            self.assertEqual(scanner._due_at(self.env.cfg.get(), "demo-bucket", scanner._load(force=True), NOW),
                             NOW - 60 + 1800)
            self.assertIsNotNone(st["next_scan_at"])
        # Past the grace period the copy is assumed dead, wherever it ran.
        scanner, b = self.mark(pid=os.getppid(), started_at=NOW - aoss.RUNNING_GRACE)
        self.assertEqual(b["state"], "pending")

    def test_mark_in_the_future_is_ignored(self):
        scanner, b = self.mark(pid=os.getppid(), started_at=NOW + 86400)
        self.assertEqual(b["state"], "pending")
        self.assertEqual(self.env.due(scanner), ["demo-bucket"])

    def test_a_scan_writes_the_host(self):
        seen = []

        def respond(req):
            seen.append(self.env.store.kv_get(aoss.STATE_KEY)["demo-bucket"]["running"])
            return 200, page_xml([("a/1", 1)])
        self.env.responder = respond
        self.env.scanner.run_scan()
        self.assertEqual(seen, [{"started_at": NOW, "pid": os.getpid(), "host": aoss.HOST_ID}])
        self.assertNotIn("running", self.env.store.kv_get(aoss.STATE_KEY)["demo-bucket"])

    def test_pid_alive(self):
        self.assertTrue(aoss._pid_alive(os.getpid()))
        self.assertTrue(aoss._pid_alive(os.getppid()))
        self.assertFalse(aoss._pid_alive(exited_pid()))
        for bad in (None, 0, -1, True, "12"):
            self.assertFalse(aoss._pid_alive(bad))

    def test_pid_alive_on_windows(self):
        def check(kernel, last_error=0):
            with mock.patch.object(aoss, "_kernel32", return_value=kernel), \
                    mock.patch.object(aoss, "_last_error", return_value=last_error):
                return aoss._pid_alive_windows(1234)
        k = FakeKernel32()
        self.assertTrue(check(k))
        self.assertEqual(k.calls, [("OpenProcess", aoss.PROCESS_QUERY_LIMITED_INFORMATION, False, 1234),
                                   ("GetExitCodeProcess", 42), ("CloseHandle", 42)])
        k = FakeKernel32(exit_code=0)
        self.assertFalse(check(k))
        self.assertEqual(k.calls[-1], ("CloseHandle", 42))
        self.assertTrue(check(FakeKernel32(exit_code=0, query_ok=False)))  # unsure: alive
        self.assertFalse(check(FakeKernel32(handle=None), aoss.ERROR_INVALID_PARAMETER))  # no such process
        self.assertTrue(check(FakeKernel32(handle=None), 5))  # access denied: it exists
        with mock.patch.object(aoss, "_kernel32", side_effect=AttributeError("WinDLL")):
            self.assertTrue(aoss._pid_alive_windows(1234))
        self.assertEqual((aoss.PROCESS_QUERY_LIMITED_INFORMATION, aoss.STILL_ACTIVE), (0x1000, 259))


class RescheduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = ScannerEnv(self.tmp.name)
        self.write_key("default", AKID)

    def tearDown(self):
        self.env.close()
        self.tmp.cleanup()

    def test_new_key_after_a_key_error_rescans_after_the_floor(self):
        env = self.env
        self.assertEqual(aoss.KEY_RETRY_MIN, config_mod._AOSS_INT_RANGES["poll_seconds"][0])
        cases = [((403, error_xml("AccessDenied")), True), ((404, error_xml("NoSuchBucket")), True),
                 ((403, error_xml("InvalidAccessKeyId")), True), ((403, error_xml("SignatureDoesNotMatch")), True),
                 ((503, error_xml("SlowDown")), False), ((500, b""), False)]
        for i, (reply, rescan) in enumerate(cases):
            env.responder = lambda req, r=reply: r
            env.now[0] += 1
            env.scanner.run_scan()
            self.assertEqual(env.due(), [], reply)
            self.write_key("default", "AKIDOTHER%d" % i)
            self.assertEqual(env.due(), [], reply)  # the refused attempt sent a request: not sooner than the floor
            env.now[0] += aoss.KEY_RETRY_MIN - 1
            self.assertEqual(env.due(), [], reply)
            env.now[0] += 1
            self.assertEqual(env.due(), ["demo-bucket"] if rescan else [], reply)
            if rescan:
                self.assertEqual(env.scanner.status(env.cfg.get(), env.now[0])["next_scan_at"], env.now[0])

    def write_key(self, profile, key_id, secret=SECRET):
        """write_credentials, with the file's modification time set from the fake clock: each
        rewrite then changes the file's signature even where file times are coarse."""
        aoss.write_credentials(self.env.cred_path, profile, key_id, secret)
        t = int(self.env.now[0] * 1e9)
        os.utime(self.env.cred_path, ns=(t, t))

    def tick_for(self, seconds, rewrite):
        """Run the scheduler every TICK seconds for ``seconds``, calling ``rewrite(i)`` before
        each tick; returns the clock times at which requests were sent."""
        env, sent, inner = self.env, [], self.env.responder
        env.responder = lambda req: (sent.append(env.now[0]), inner(req))[1]
        try:
            for i in range(int(seconds // aoss.TICK)):
                env.now[0] += aoss.TICK
                rewrite(i)
                env.scanner._tick()
        finally:
            env.responder = inner
        return sent

    def test_rewrites_that_keep_the_key_send_nothing(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        start = env.now[0]
        # A tool that keeps rewriting another profile of a shared credentials file.
        sent = self.tick_for(1790, lambda i: self.write_key("work", "AKIDWORK%04d" % i, "w"))
        self.assertEqual(sent, [])
        self.assertEqual(env.now[0], start + 1790)
        self.assertEqual(self.tick_for(10, lambda i: None), [start + 1800])  # the interval, as usual
        digest = env.scanner._tried["demo-bucket"][1]
        self.assertNotIn(digest.hex(), json.dumps(env.store.kv_get(aoss.STATE_KEY)))
        # A restart after the file was rewritten: the key that was refused is not known, and the
        # new process rescans once, after the floor.
        env.scanner = env.make()
        sent = self.tick_for(1790, lambda i: self.write_key("work", "AKIDNEXT%04d" % i, "w"))
        self.assertEqual(sent, [start + 1800 + aoss.KEY_RETRY_MIN])

    def test_a_restart_before_a_rewrite_keeps_the_key_known(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        start = env.now[0]
        env.scanner = env.make()
        self.assertEqual(self.tick_for(aoss.TICK, lambda i: None), [])  # it looks before the file changes
        self.assertEqual(env.scanner._tried["demo-bucket"][0], start)
        sent = self.tick_for(1790, lambda i: self.write_key("work", "AKIDWORK%04d" % i, "w"))
        self.assertEqual(sent, [start + 1800])

    def tick_copies(self, copies, seconds, rewrite):
        """Run several copies of the panel on one data directory every TICK seconds for
        ``seconds``: the first copy ticks, then ``rewrite(i)`` writes the file, then the other
        copies tick (the worst case: the others first look after the file changed). Returns
        the clock times at which requests were sent."""
        env, sent, inner = self.env, [], self.env.responder
        env.responder = lambda req: (sent.append(env.now[0]), inner(req))[1]
        try:
            for i in range(int(seconds // aoss.TICK)):
                env.now[0] += aoss.TICK
                copies[0]._tick()
                rewrite(i)
                for c in copies[1:]:
                    c._tick()
        finally:
            env.responder = inner
        return sent

    def test_two_copies_and_a_shared_file_keep_the_interval(self):
        # The desktop app and `top` on one data directory, while a tool keeps rewriting another
        # profile of the credentials file: neither copy rescans the refused bucket early.
        for first in (0, 1):
            with self.subTest(first=first):
                env = self.env
                env.responder = lambda req: (200, page_xml([("a/1", 10)]))
                env.scanner.run_scan()  # a good scan; the tenant then blocks public reads
                start = env.now[0]
                env.responder = lambda req: (403, error_xml("AccessDenied"))
                copies = [env.scanner, env.make()]
                copies = copies[first:] + copies[:first]
                sent = self.tick_copies(copies, 7200, lambda i: self.write_key("work", "AKIDWORK%04d" % i, "w"))
                self.assertEqual(sent, [start + 1800 * k for k in range(1, 5)])
                self.env.close()
                self.tmp.cleanup()
                self.setUp()

    def test_a_copy_started_later_rescans_at_most_once(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        start = env.now[0]
        env.now[0] += aoss.TICK
        self.write_key("work", "AKIDWORKSTART", "w")
        # `top` starts after the file changed: it cannot tell the refused key, and rescans once
        # after the floor. From then on both copies know the key and keep the interval.
        later = env.make()
        sent = self.tick_copies([env.scanner, later], 7200, lambda i: self.write_key("work", "AKIDWORK%04d" % i, "w"))
        floor = start + aoss.KEY_RETRY_MIN
        self.assertEqual(sent, [floor] + [floor + 1800 * k for k in range(1, 4)])

    def test_another_copy_still_picks_up_a_new_key(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        copies = [env.scanner, env.make()]
        self.tick_copies(copies, aoss.TICK, lambda i: None)  # copy 0 is refused
        start = env.now[0]
        # The user writes a new key once; the copy that did not make the refused attempt is the
        # first to look, and rescans after the floor. The other copy then keeps the interval.
        sent = self.tick_copies(copies[::-1], 3600,
                                lambda i: self.write_key("default", "AKIDNEWKEY") if i == 4 else None)
        self.assertEqual(sent, [start + aoss.KEY_RETRY_MIN, start + aoss.KEY_RETRY_MIN + 1800])
        self.assertEqual({s._tried["demo-bucket"][0] for s in copies}, {sent[-1]})

    def test_a_new_key_every_tick_scans_once_per_floor(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        start = env.now[0]
        sent = self.tick_for(1790, lambda i: self.write_key("default", "AKIDNEW%04d" % i))
        self.assertEqual(sent, [start + k * aoss.KEY_RETRY_MIN for k in range(1, 6)])

    def test_key_change_waits_while_another_copy_scans(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("AccessDenied"))
        env.scanner.run_scan()
        self.write_key("default", "AKIDOTHER")
        env.now[0] += aoss.KEY_RETRY_MIN
        self.assertEqual(env.due(), ["demo-bucket"])
        state = env.store.kv_get(aoss.STATE_KEY)
        state["demo-bucket"]["running"] = {"started_at": env.now[0] - 5, "pid": 1, "host": "0123456789abcdef"}
        env.store.kv_set(aoss.STATE_KEY, state)
        self.assertEqual(env.due(), [])  # that scan reads the new key itself

    def test_broken_key_file_after_a_refusal_waits_for_the_floor(self):
        env = self.env
        env.responder = lambda req: (403, error_xml("InvalidAccessKeyId"))
        env.scanner.run_scan()
        with open(env.cred_path, "w", encoding="utf-8") as f:
            f.write("[default]\naws_access_key_id = only the id\n")
        self.assertEqual(env.due(), [])
        env.now[0] += aoss.KEY_RETRY_MIN
        self.assertEqual(env.due(), ["demo-bucket"])
        env.scanner.run_scan()  # fails here, without a request
        self.assertEqual(len(env.opener.requests), 1)
        self.write_key("default", "AKIDOTHER")
        self.assertEqual(env.due(), ["demo-bucket"])  # that attempt sent nothing: at once

    def test_new_key_after_a_good_scan_waits_for_the_interval(self):
        env = self.env
        env.scanner.run_scan()
        aoss.write_credentials(env.cred_path, "default", "AKIDOTHER", SECRET)
        self.assertEqual(env.due(), [])

    def test_clock_set_back_after_a_skew_error(self):
        env = self.env
        env.now[0] = NOW + 86400  # this computer's clock is a day ahead
        env.responder = lambda req: (403, error_xml("RequestTimeTooSkewed"))
        self.assertTrue(env.scanner.request_scan()["ok"])
        env.scanner._tick()
        b = env.scanner.status(env.cfg.get(), env.now[0])["buckets"][0]
        self.assertEqual(b["error"]["kind"], "clock_skew")
        env.now[0] = NOW  # fixed, as the hint says
        env.mono[0] += 5
        self.assertEqual(env.due(), ["demo-bucket"])  # not a day plus the interval later
        st = env.scanner.status(env.cfg.get(), env.now[0])
        self.assertEqual(st["next_scan_at"], NOW)
        self.assertEqual(st["manual_ready_at"], NOW + 55)
        env.mono[0] += 56
        self.assertTrue(env.scanner.request_scan()["ok"])  # the button counts on the monotonic clock
        self.assertEqual(env.scanner.request_scan()["retry_after"], 61)


class KeyCommandTests(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(aoss.__file__)))

    def test_from_a_checkout(self):
        default = paths.data_dir(None, environ={})
        self.assertEqual(aoss.key_command(default, frozen=False, windows=False),
                         "cd %s && python3 -m scpanel aoss-key" % shlex.quote(self.ROOT))
        self.assertEqual(aoss.key_command(None, frozen=False, windows=False),
                         "cd %s && python3 -m scpanel aoss-key" % shlex.quote(self.ROOT))
        other = os.path.join(tempfile.gettempdir(), "my data")
        self.assertEqual(aoss.key_command(other, frozen=False, windows=False),
                         "cd %s && python3 -m scpanel aoss-key --data-dir %s"
                         % (shlex.quote(self.ROOT), shlex.quote(os.path.abspath(other))))
        # SCPANEL_HOME of the panel is not assumed in the user's terminal.
        self.assertIn("--data-dir", aoss.key_command(other, frozen=False, windows=False,
                                                     environ={"SCPANEL_HOME": other}))
        self.assertEqual(aoss.key_command(None, frozen=False, windows=True),
                         "cd '%s'; py -m scpanel aoss-key" % self.ROOT)

    def test_frozen_builds(self):
        self.assertEqual(aoss.key_command(None, frozen=True, windows=True,
                                          executable="C:\\Program Files\\SLAI Panel\\SLAI Panel.exe"),
                         "& 'C:\\Program Files\\SLAI Panel\\scpanel.exe' aoss-key")
        self.assertEqual(aoss.key_command("D:\\it's", frozen=True, windows=True, executable="C:\\p\\scpanel.exe"),
                         "& 'C:\\p\\scpanel.exe' aoss-key --data-dir 'D:\\it''s'")
        self.assertEqual(aoss.key_command(None, frozen=True, windows=False,
                                          executable="/home/me/.local/share/slai-panel/bundle/slai-panel"),
                         "/home/me/.local/share/slai-panel/bundle/slai-panel aoss-key")

    def test_scanner_uses_it_in_hints_and_status(self):
        with tempfile.TemporaryDirectory() as d:
            env = ScannerEnv(d)
            try:
                cmd = env.scanner.key_command
                self.assertIn("aoss-key --data-dir", cmd)
                env.scanner.run_scan()  # no credentials file yet
                st = env.scanner.status(env.cfg.get(), NOW)
                self.assertEqual(st["credentials"]["key_command"], cmd)
                self.assertIn(cmd, st["buckets"][0]["error"]["hint"])
                aoss.write_credentials(env.cred_path, "default", AKID, SECRET)
                env.responder = lambda req: (403, error_xml("InvalidAccessKeyId"))
                env.scanner.run_scan()
                self.assertIn(cmd, env.scanner.status(env.cfg.get(), NOW)["buckets"][0]["error"]["hint"])
            finally:
                env.close()


class NetworkHintTests(unittest.TestCase):
    def refused(self, exc, path_style=False, bucket="demo-bucket"):
        def respond(req):
            raise exc
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, path_style=path_style, opener=FakeOpener(respond))
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page(bucket)
        return ctx.exception

    def test_errors_name_the_host_contacted(self):
        dns = urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided"))
        e = self.refused(dns)
        self.assertIn("连不上 demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)
        self.assertIn("用路径方式访问", e.hint)
        for kw in ({"path_style": True}, {"bucket": "demo.bucket"}):
            e = self.refused(dns, **kw)
            self.assertIn("连不上 aoss.cn-sh-01b.sensecoreapi-oss.cn，", e.hint)
            self.assertNotIn("用路径方式访问", e.hint)
        # Refused connections are not a name problem.
        e = self.refused(urllib.error.URLError(ConnectionRefusedError(61, "refused")))
        self.assertNotIn("用路径方式访问", e.hint)
        e = self.refused(socket.timeout("timed out"))
        self.assertIn("demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)

    def test_tls_hint(self):
        bad = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
        e = self.refused(bad)
        self.assertIn("demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)
        self.assertIn("打开“用路径方式访问”再试", e.hint)
        self.assertIn("Install Certificates.command", e.hint)
        self.assertNotIn("桶名里有点", e.hint)
        e = self.refused(bad, path_style=True)
        self.assertNotIn("路径方式", e.hint)
        self.assertIn("根证书", e.hint)


class TlsTests(unittest.TestCase):
    def paths(self, cafile=None, capath=None):
        return ssl.DefaultVerifyPaths(cafile, capath, "SSL_CERT_FILE", "/nowhere/cert.pem", "SSL_CERT_DIR", "/nowhere/certs")

    @unittest.skipUnless(os.name == "posix", "the fallback is for macOS and Linux")
    def test_fallback_only_when_the_defaults_are_empty(self):
        with tempfile.TemporaryDirectory() as d:
            bundle = os.path.join(d, "ca-bundle.crt")
            with open(bundle, "w") as f:
                f.write("-----BEGIN CERTIFICATE-----\n")
            empty, full = os.path.join(d, "empty"), os.path.join(d, "full")
            os.makedirs(empty)
            os.makedirs(full)
            open(os.path.join(full, "0123abcd.0"), "w").close()
            cands = (os.path.join(d, "missing.pem"), bundle)
            self.assertEqual(aoss.fallback_ca_bundle(self.paths(), cands), bundle)
            self.assertEqual(aoss.fallback_ca_bundle(self.paths(capath=empty), cands), bundle)
            self.assertIsNone(aoss.fallback_ca_bundle(self.paths(cafile=bundle), cands))
            self.assertIsNone(aoss.fallback_ca_bundle(self.paths(capath=full), cands))
            self.assertIsNone(aoss.fallback_ca_bundle(self.paths(), (os.path.join(d, "missing.pem"),)))

    def test_never_on_windows(self):
        with mock.patch.object(aoss.os, "name", "nt"):
            self.assertIsNone(aoss.fallback_ca_bundle(self.paths(), ("/etc/ssl/cert.pem",), isfile=lambda p: True))

    def test_context_loads_the_fallback(self):
        ctx = mock.Mock()
        with mock.patch.object(aoss.ssl, "create_default_context", return_value=ctx), \
                mock.patch.object(aoss, "fallback_ca_bundle", return_value="/etc/pki/tls/certs/ca-bundle.crt"):
            self.assertIs(aoss.tls_context(), ctx)
        ctx.load_verify_locations.assert_called_once_with(cafile="/etc/pki/tls/certs/ca-bundle.crt")
        ctx = mock.Mock()
        ctx.load_verify_locations.side_effect = ssl.SSLError("bad bundle")
        with mock.patch.object(aoss.ssl, "create_default_context", return_value=ctx), \
                mock.patch.object(aoss, "fallback_ca_bundle", return_value="/etc/ssl/cert.pem"):
            self.assertIs(aoss.tls_context(), ctx)  # a broken bundle is skipped, not fatal
        with mock.patch.object(aoss, "fallback_ca_bundle", return_value=None):
            ctx = aoss.tls_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_opener_uses_the_context(self):
        handlers = [h for h in aoss.build_opener().handlers if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(handlers), 1)
        self.assertEqual(handlers[0]._context.verify_mode, ssl.CERT_REQUIRED)


class CredentialsEditTests(unittest.TestCase):
    """Rewriting an existing credentials file changes the one profile and nothing else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "credentials")

    def tearDown(self):
        self.tmp.cleanup()

    def write_raw(self, data, path=None):
        with open(path or self.path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    def read_raw(self, path=None):
        with open(path or self.path, "rb") as f:
            return f.read()

    def test_comments_and_other_profiles_are_kept(self):
        original = ("# work account, rotate in March\n[work]\naws_access_key_id = AKIDWORK\n"
                    "aws_secret_access_key = w\n; region note\nregion = cn-sh-01b\n")
        self.write_raw(original)
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        text = self.read_raw().decode("utf-8")
        self.assertTrue(text.startswith(original))
        self.assertEqual(text[len(original):], "\n[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n"
                         % (AKID, SECRET))
        self.assertEqual(aoss.load_credentials(self.path, "work").key_id, "AKIDWORK")
        self.assertEqual(aoss.load_credentials(self.path).secret, SECRET)

    def test_keys_are_replaced_in_place(self):
        self.write_raw("[default]\n# the old key\nAWS_ACCESS_KEY_ID = OLDID\nregion = cn-sh-01b\n"
                       "aws_secret_access_key = old\n  continued\n\n[work]\naws_access_key_id = W\n"
                       "aws_secret_access_key = w\n")
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(self.read_raw().decode("utf-8"),
                         "[default]\n# the old key\naws_access_key_id = %s\nregion = cn-sh-01b\n"
                         "aws_secret_access_key = %s\n\n[work]\naws_access_key_id = W\naws_secret_access_key = w\n"
                         % (AKID, SECRET))

    def test_indented_options_keep_their_indent(self):
        self.write_raw("[default]\n  aws_access_key_id = OLD\n  region = x\n")
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(self.read_raw().decode("utf-8"), "[default]\n  aws_access_key_id = %s\n  region = x\n"
                         "aws_secret_access_key = %s\n" % (AKID, SECRET))
        c = aoss.load_credentials(self.path)
        self.assertEqual((c.key_id, c.secret), (AKID, SECRET))
        self.write_raw("[default]\n\taws_access_key_id = OLD\n\taws_secret_access_key = old\n\t  more\n"
                       "\tregion = x\n[work]\n  x = 1\n")
        aoss.write_credentials(self.path, "default", "AKIDOTHER", SECRET)
        self.assertEqual(self.read_raw().decode("utf-8"), "[default]\n\taws_access_key_id = AKIDOTHER\n"
                         "\taws_secret_access_key = %s\n\tregion = x\n[work]\n  x = 1\n" % SECRET)
        parser = configparser.RawConfigParser()
        parser.read(self.path)
        self.assertEqual(parser.get("default", "region"), "x")
        self.assertEqual(parser.get("work", "x"), "1")

    def test_missing_key_goes_at_the_end_of_its_section(self):
        self.write_raw("[default]\naws_access_key_id = OLDID\n\n# about work\n[work]\nx = 1")
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(self.read_raw().decode("utf-8"),
                         "[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n\n# about work\n[work]\nx = 1"
                         % (AKID, SECRET))
        self.write_raw("[work]\nx = 1")  # no newline at the end
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(self.read_raw().decode("utf-8"),
                         "[work]\nx = 1\n\n[default]\naws_access_key_id = %s\naws_secret_access_key = %s\n" % (AKID, SECRET))

    def test_line_endings_and_encodings_are_kept(self):
        self.write_raw("; keys\r\n[default]\r\naws_access_key_id = OLDID\r\naws_secret_access_key = old\r\n")
        aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(self.read_raw(), ("; keys\r\n[default]\r\naws_access_key_id = %s\r\naws_secret_access_key = %s\r\n"
                                           % (AKID, SECRET)).encode("ascii"))
        # PowerShell 5.1: UTF-8 with a byte order mark, or UTF-16.
        body = "[default]\r\naws_access_key_id = %s\r\naws_secret_access_key = %s\r\n" % (AKID, SECRET)
        self.write_raw(codecs.BOM_UTF8 + body.encode("utf-8"))
        self.assertEqual(aoss.load_credentials(self.path).secret, SECRET)
        self.assertIsNone(aoss.check_credentials_file(self.path))
        aoss.write_credentials(self.path, "work", "AKIDWORK", "w")
        self.assertTrue(self.read_raw().startswith(codecs.BOM_UTF8 + body.encode("utf-8")))
        self.assertEqual(aoss.load_credentials(self.path, "work").key_id, "AKIDWORK")
        self.write_raw(body.encode("utf-16"))
        self.assertEqual(aoss.load_credentials(self.path).key_id, AKID)
        aoss.write_credentials(self.path, "work", "AKIDWORK", "w")
        self.assertTrue(self.read_raw().startswith(codecs.BOM_UTF16_LE) or self.read_raw().startswith(codecs.BOM_UTF16_BE))
        self.assertEqual(aoss.load_credentials(self.path).key_id, AKID)
        self.write_raw(b"\xff\x00[default]\n")
        with self.assertRaises(aoss.AossError) as ctx:
            aoss.load_credentials(self.path)
        self.assertEqual(ctx.exception.kind, "bad_credentials")
        self.assertIn("UTF-8", ctx.exception.hint)
        self.assertEqual(aoss.check_credentials_file(self.path), "unreadable")

    def test_large_shared_file_is_kept_whole(self):
        # Seventy profiles with session tokens: past 64 KiB, the old limit.
        token = "T" * 900
        parts = ["[p%d]\naws_access_key_id = AKID%d\naws_secret_access_key = s%d\naws_session_token = %s\n\n"
                 % (i, i, i, token) for i in range(70)]
        original = "".join(parts)
        self.assertGreater(len(original), 65536)
        self.write_raw(original)
        self.assertIsNone(aoss.check_credentials_file(self.path))
        aoss.write_credentials(self.path, "aoss", AKID, SECRET)
        text = self.read_raw().decode("utf-8")
        self.assertTrue(text.startswith(original))
        parser = configparser.RawConfigParser()
        parser.read_string(text)
        self.assertEqual(len(parser.sections()), 71)
        self.assertEqual(parser.get("p69", "aws_session_token"), token)

    def test_too_large_file_is_refused_untouched(self):
        original = "[default]\n" + "# filler\n" * (aoss.MAX_CREDENTIALS_FILE // 9 + 1)
        self.write_raw(original)
        self.assertEqual(aoss.check_credentials_file(self.path), "too_large")
        with self.assertRaises(aoss.CredentialsFileError) as ctx:
            aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(ctx.exception.reason, "too_large")
        self.assertEqual(self.read_raw().decode("utf-8"), original)
        with self.assertRaises(aoss.AossError) as ctx:
            aoss.load_credentials(self.path)
        self.assertEqual(ctx.exception.kind, "bad_credentials")
        self.assertIn("1024 KB", ctx.exception.hint)

    def test_unsafe_edit_is_refused(self):
        original = "[default]\naws_access_key_id = OLDID\n"
        self.write_raw(original)
        with mock.patch.object(aoss, "_with_profile", return_value="[default]\nx = 1\n"):
            with self.assertRaises(aoss.CredentialsFileError) as ctx:
                aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(ctx.exception.reason, "unsafe")
        text = "".join(traceback.format_exception(type(ctx.exception), ctx.exception, ctx.exception.__traceback__))
        self.assertNotIn(SECRET, text)
        self.assertNotIn(AKID, text)
        self.assertEqual(self.read_raw().decode("utf-8"), original)
        self.write_raw("not an ini file\n")
        self.assertEqual(aoss.check_credentials_file(self.path), "not_ini")
        with self.assertRaises(aoss.CredentialsFileError):
            aoss.write_credentials(self.path, "default", AKID, SECRET)
        self.assertEqual(os.listdir(self.tmp.name), ["credentials"])  # no temporary file left

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "symbolic links")
    def test_symbolic_link_stays_a_link(self):
        real = os.path.join(self.tmp.name, "dotfiles", "credentials")
        os.makedirs(os.path.dirname(real))
        self.write_raw("[work]\naws_access_key_id = W\naws_secret_access_key = w\n", real)
        os.chmod(real, 0o644)
        os.symlink(real, self.path)
        self.assertEqual(aoss.write_credentials(self.path, "aoss", AKID, SECRET), os.path.realpath(real))
        self.assertTrue(os.path.islink(self.path))
        self.assertEqual(aoss.load_credentials(real, "aoss").secret, SECRET)
        self.assertEqual(aoss.load_credentials(real, "work").key_id, "W")
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(os.path.dirname(real))), ["credentials"])


if __name__ == "__main__":
    unittest.main()
