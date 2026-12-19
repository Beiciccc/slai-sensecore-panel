"""AOSS: SigV4 signing, ListObjectsV2 parsing and paging, error hints, the scanner, secrecy.

No test touches the network: requests go to a fake opener, or to an HTTP server on
127.0.0.1 started by the test itself.
"""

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


def pager(pages):
    """Responder serving ``pages`` (lists of objects) in order, linked by continuation tokens."""
    def respond(req):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.full_url).query))
        i = int(q.get("continuation-token", "tok0")[3:])
        more = i + 1 < len(pages)
        return 200, page_xml(pages[i], truncated=more, token="tok%d" % (i + 1) if more else None,
                             prev=q.get("continuation-token"))
    return respond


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
        self.assertEqual(rows[0], {"name": "f60/", "bytes": 600, "objects": 60})
        self.assertEqual(other, {"folders": 10, "bytes": sum(i * 10 for i in range(1, 11)),
                                 "objects": sum(range(1, 11))})
        self.assertIsNone(aoss.folder_rows({"a/": [1, 1]})[1])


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
        r = aoss.scan_bucket(client, "demo-bucket", "", max_pages=20)
        self.assertEqual((r["objects"], r["total_bytes"], r["pages"], r["truncated"]), (2001, 3005, 3, False))
        self.assertEqual([f["name"] for f in r["folders"]], ["b/", "a/", ""])
        self.assertEqual(r["folders_total"], 3)
        tokens = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(q.full_url).query)).get("continuation-token")
                  for q in opener.requests]
        self.assertEqual(tokens, [None, "tok1", "tok2"])

    def test_page_cap_gives_lower_bounds(self):
        pages = [[("a/%d" % i, 1) for i in range(1000)] for _ in range(5)]
        client, opener = self.client(pager(pages))
        r = aoss.scan_bucket(client, "demo-bucket", "", max_pages=2)
        self.assertEqual((r["objects"], r["pages"], r["truncated"]), (2000, 2, True))
        self.assertEqual(len(opener.requests), 2)

    def test_server_that_gives_no_way_on(self):
        for token in (None, "same"):
            def respond(req, token=token):
                return 200, page_xml([("a", 1)], truncated=True, token=token)
            client, opener = self.client(respond)
            r = aoss.scan_bucket(client, "demo-bucket", "", max_pages=10)
            self.assertTrue(r["truncated"])
            self.assertLessEqual(len(opener.requests), 2)

    def test_scan_stops_when_asked(self):
        stop = threading.Event()
        stop.set()
        client, _ = self.client(pager([[("a", 1)]]))
        with self.assertRaises(aoss.AossError) as ctx:
            aoss.scan_bucket(client, "demo-bucket", "", stop=stop)
        self.assertEqual(ctx.exception.kind, "cancelled")


class ErrorHintTests(unittest.TestCase):
    def fail(self, responder):
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, opener=FakeOpener(responder), clock=lambda: NOW)
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page("demo-bucket")
        return ctx.exception

    def test_http_errors(self):
        cases = [
            (403, error_xml("AccessDenied"), "denied", "禁止公网读"),
            (403, b"", "denied", "禁止公网读"),
            (403, error_xml("SignatureDoesNotMatch"), "signature", "本机时间"),
            (403, error_xml("RequestTimeTooSkewed"), "clock_skew", "自动设置时间"),
            (403, error_xml("InvalidAccessKeyId"), "invalid_key", "aoss-key"),
            (400, error_xml("AuthorizationHeaderMalformed"), "region", "AOSS 区域"),
            (404, error_xml("NoSuchBucket"), "no_bucket", "桶名"),
            (301, error_xml("PermanentRedirect"), "redirect", "AOSS 地址"),
            (503, error_xml("SlowDown"), "rate_limited", "扫描间隔"),
            (500, error_xml("InternalError"), "server", "InternalError"),
            (502, b"<html>bad gateway</html>", "server", "HTTP 502"),
        ]
        for status, body, kind, words in cases:
            e = self.fail(lambda req, s=status, b=body: (s, b))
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
            e = self.fail(respond)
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
                    with mock.patch.object(aoss, "scan_bucket", side_effect=ValueError("boom " + SECRET)):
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
        r = aoss.scan_bucket(self.client(), "demo-bucket", "", max_pages=5)
        self.assertEqual((r["objects"], r["total_bytes"], r["pages"], r["truncated"]), (1001, 3007, 2, False))
        self.assertEqual({f["name"] for f in r["folders"]}, {"proj/", "中文 资料/"})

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
        self.responder = lambda req: (200, page_xml([("a/1", 10), ("b/2", 5)]))
        self.opener = FakeOpener(lambda req: self.responder(req))
        self.scans = []
        self.scanner = self.make()

    def make(self):
        return aoss.AossScanner(self.cfg, self.store, data_dir=self.dir, clock=lambda: self.now[0],
                                monotonic=lambda: self.mono[0], opener=self.opener,
                                on_scan=lambda: self.scans.append(self.now[0]))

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
        self.assertIn("禁止公网读", b["error"]["hint"])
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
        r = aoss.scan_bucket(client, "demo-bucket", "", max_pages=20)
        world = demo.DemoAoss()
        n = world.count("demo-bucket", NOW)
        self.assertEqual((r["objects"], r["truncated"], r["total_bytes"]), (n, False, world.totals("demo-bucket", n)))
        names = {f["name"] for f in r["folders"]}
        self.assertIn("中文 资料/", names)  # URL-encoded in the reply, decoded by the parser
        self.assertIn("", names)
        r = aoss.scan_bucket(client, "demo-archive", "", max_pages=20)
        self.assertEqual((r["objects"], r["truncated"]), (20000, True))
        r = aoss.scan_bucket(client, "demo-bucket", "datasets/", max_pages=20)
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
                archive = store.aoss_samples_since(0, "demo-archive")
                self.assertTrue(all(s["truncated"] for s in archive))
                self.assertFalse(any(s["truncated"] for s in store.aoss_samples_since(0, "demo-bucket")))
            finally:
                store.close()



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
    def fail(self, exc, path_style=False, bucket="demo-bucket"):
        def respond(req):
            raise exc
        client = aoss.AossClient(ENDPOINT, "cn-sh-01b", CREDS, path_style=path_style, opener=FakeOpener(respond))
        with self.assertRaises(aoss.AossError) as ctx:
            client.list_page(bucket)
        return ctx.exception

    def test_errors_name_the_host_contacted(self):
        dns = urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided"))
        e = self.fail(dns)
        self.assertIn("连不上 demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)
        self.assertIn("用路径方式访问桶", e.hint)
        for kw in ({"path_style": True}, {"bucket": "demo.bucket"}):
            e = self.fail(dns, **kw)
            self.assertIn("连不上 aoss.cn-sh-01b.sensecoreapi-oss.cn：", e.hint)
            self.assertNotIn("用路径方式访问桶", e.hint)
        # Refused connections are not a name problem.
        e = self.fail(urllib.error.URLError(ConnectionRefusedError(61, "refused")))
        self.assertNotIn("用路径方式访问桶", e.hint)
        e = self.fail(socket.timeout("timed out"))
        self.assertIn("demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)

    def test_tls_hint(self):
        bad = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
        e = self.fail(bad)
        self.assertIn("demo-bucket.aoss.cn-sh-01b.sensecoreapi-oss.cn", e.hint)
        self.assertIn("打开“用路径方式访问桶”再试", e.hint)
        self.assertIn("Install Certificates.command", e.hint)
        self.assertNotIn("桶名里有点", e.hint)
        e = self.fail(bad, path_style=True)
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
