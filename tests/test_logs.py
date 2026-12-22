import base64
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

import _util  # noqa: F401  (puts the package on the path)

from scpanel import logs
from scpanel.logs import (IDLE, MASK, MAX_BYTES, MAX_CHARS, MAX_LINES, MAX_RAW, QUIET, READ_LINES, REST, LogError,
                          LogManager, LogText, Masker, mask_line)
from scpanel.sco import LogStream, Sco, ScoError


def random_bytes(seed, n=64):
    """Bytes without a pattern that are the same in every run."""
    return b"".join(hashlib.sha256(("%s-%d" % (seed, i)).encode()).digest() for i in range(n // 32 + 1))[:n]


def base64_text(seed, chars):
    return base64.b64encode(random_bytes(seed, chars)).decode()[:chars]


# What the names in the lines below stand for. The shapes of known services are put together here,
# so that no scanner takes this file for a leak.
SAMPLES = {
    "HEX32": hashlib.sha256(b"32").hexdigest()[:32],
    "HEX40": hashlib.sha256(b"40").hexdigest()[:40],
    "HEX64": hashlib.sha256(b"64").hexdigest(),
    "BASE40": base64_text("base", 40),
    "URL43": base64.urlsafe_b64encode(random_bytes("url", 32)).decode().rstrip("="),
    "PERCENT": base64_text("percent", 26) + "%2B%3D",
    "UUID": "123e4567-e89b-12d3-a456-426614174000",
    "AWSID": "AKIA" + "Q7WERT2YUIOP3ASD",
    "ALIID": "LTAI" + "5tDemoDemoDemo12",
    "HFTOKEN": "hf" + "_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7",
    "GHTOKEN": "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
    "SKPROJ": "sk" + "-proj-" + "a1B2c3D4e5F6g7H8i9J0",
    "XOX": "xox" + "b-1234567890-abcdefghij",
    "JWT": "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0" + "." + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
}


def fill(line):
    for name, value in SAMPLES.items():
        line = line.replace(name, value)
    return line


# A secret stands between « and ».
SECRETS = {
    "environment": r"""
AWS_ACCESS_KEY_ID=«AWSID»
AWS_SECRET_ACCESS_KEY=«BASE40»
AWS_SESSION_TOKEN=«abc»
WANDB_API_KEY=«HEX40»
DB_PASSWORD=«correct horse battery staple»
MYSQL_PWD=«hunter2»
DB_PASS=«hunter2»
export SSHPASS=«hunter2»
declare -x HF_TOKEN="«hf_abc»"
+ export AWS_SECRET_ACCESS_KEY=«BASE40»
+ OPENAI_API_KEY=«abc»
[rank0] DB_PASSWORD=«hunter2» DB_HOST=db1
{'HF_TOKEN': '«abc»', 'LR': '1'}
environ({'LR': '1', 'WANDB_API_KEY': '«abc»'})
[('LR', '1'), ('WANDB_API_KEY', '«abc»'), ('X', '2')]
os.environ["WANDB_API_KEY"] = "«abc»"
GPG_KEY=«HEX40»
HF_TOKEN_READ=«abc»
WANDB_API_KEY_2=«abc»
GOOGLE_CREDENTIALS_JSON=«abc»
""",
    "json, python and yaml": r"""
{"api_key": "«abc»", "model": "demo-7b"}
{"access_key_id":"«demo»","access_key_secret":"«x/y+z==»"}
{"secretAccessKey" : "«abc»", "accessKeyId" : "«abc»"}
{'password': '«hunter2»', 'user': 'demo'}
{'api_keys': «['one', 'two']», 'n': 2}
{"cfg": "{\"api_key\": \"«abc»\", \"lr\": 1}"}
{"password": "«a\"b, c»", "x": 1}
{'x-api-key': b'«abc»'}
{'credentials': «{'user': 'demo', 'x': 'hunter2'}», 'n': 2}
Namespace(api_key='«k-1»', lr=0.1)
Namespace(api_key=«k-1», lr=0.1)
trainer.logger.wandb_api_key=«abc»
api_key: «hunter2»
  - password: «hunter2»
  "auth": "«BASE40»",
client_secret=>«abc»
AccountKey=«BASE40==;EndpointSuffix=x»
{"timestamp": "1796679200", "sign": "«BASE40»"}
{"env": [{"name": "WANDB_API_KEY", "value": "«abc»"}, {"name": "LR", "value": "1"}]}
{"password": "«no one knows»", "x": 1}
username/password: «demo/hunter2»
""",
    "command lines": r"""
python run.py --api-key «abc» --lr 1e-4
python run.py --api-key=«abc» --lr 1e-4
--wandb_token «abc» --x 1
Command '['python', 'run.py', '--api-key', '«abc»', '--lr', '1e-4']' returned non-zero exit status 1.
docker run -e WANDB_API_KEY=«abc» --env "LR=1" demo/agent:latest
--env=LR:1,WANDB_API_KEY:«abc,SEED:2»
huggingface-cli login --token «HFTOKEN»
wandb login «HEX40»
wandb login --relogin «HEX40»
docker login -u demo -p «hunter2» registry.example
mysql -u root -p«hunter2» demo
curl -u demo:«hunter2» https://a.example
curl --cookie «sid=abc» https://a.example
curl -H 'Authorization: Bearer «abc def»' https://a.example/v1
sshpass -p «hunter2» ssh demo@host
kubectl create secret generic x --from-literal=password=«hunter2»
machine api.example login demo password «hunter2»
+ ossutil config -e oss.example -i demo -k «hunter2»
+ ossutil64 config -e oss.example -i demo -k «hunter2» -c /root/.ossutilconfig
+ obsutil config -i=demo -k=«hunter2» -e=obs.example
+ coscmd config -a demo -s «hunter2» -b b
+ mc alias set aoss https://aoss.example demo «hunter2»
+ mc config host add aoss https://aoss.example demo «hunter2» --api S3v4
+ swanlab login -k «hunter2»
+ swanlab login --api-key «hunter2»
+ redis-cli -h 10.0.0.12 -a «hunter2» ping
""",
    "headers": r"""
Authorization: Bearer «abc»
authorization: Basic «dXNlcjpwYXNz»
{'Authorization': 'Bearer «abc.def»', 'Accept': '*/*'}
('Authorization', 'Basic «abc»')
Authorization: AWS4-HMAC-SHA256 «Credential=AWSID/20261221/r/s3/aws4_request, SignedHeaders=host, Signature=HEX64»
X-Auth-Token: «abc»
Set-Cookie: «sid=abc; Path=/»
retry with Bearer «abcdef123456», attempt 2
""",
    "addresses": r"""
git clone https://demo:«hunter2»@git.example/a.git
https://demo:«hunter2»@git.example:8443/x and https://a:«b1»@c
redis://:«hunter2»@10.0.0.1:6379/0
redis://:«12345»@host:6379
postgres://u:«p@ss/word»@db:5432/x
https://«HEX40»@git.example/a.git
s3://«HEX32»:«BASE40»@s3.example/bucket
pip install git+https://demo:«hunter2@git.example/demo/agent.git»@v1.2
pull http://10.0.0.1:8080/a,https://demo:«hunter2»@git.example/b
proxy=http://demo:«hunter2»@proxy:3128 no_proxy=x
jdbc:mysql://db/x?user=demo&password=«hunter2»&ssl=1
http://127.0.0.1:8888/lab?token=«HEX40»
https://chat.example/send?access_token=«abc»&x=1
https://chat.example/send?key=«UUID»
https://s3.example/b/k?X-Amz-Credential=«AWSID%2F20261221»&X-Amz-Expires=600&X-Amz-Signature=«HEX64»
https://oss.example/b/k?OSSAccessKeyId=«demo»&Expires=600&Signature=«PERCENT»
https://open.feishu.cn/open-apis/bot/v2/hook/«UUID»
""",
    "shapes": r"""
using «AWSID» and «ALIID»
«HFTOKEN» «GHTOKEN»
client = OpenAI(«SKPROJ»)
«XOX», «JWT»
got «ms-UUID»
<SecretAccessKey>«BASE40»</SecretAccessKey><User>demo</User>
""",
    "long strings after a word": r"""
token «HEX40»
Your API key is «HEX32»
key -> «BASE40»
The key '«HEX64»' is used
TOKEN=«UUID»
token: «URL43»
tokens: ['«HEX32»', '«HEX40»']
keys «HEX32» and «BASE40»
AK: «HEX32», SK: «BASE40»
session_key=«BASE40»
AWS_SECRET_ACCESS_KEY;«BASE40»
password;«BASE40»
client_secret; «HEX40»; region;cn
Incorrect API key provided: «HEX32»
token (valid until 2026-12-31): «HEX40»
""",
    "sentences and tables": r"""
The password is «hunter2»
The password for user demo is «hunter2»
Password for https://demo@git.example: «hunter2»
API key: «hunter2»
API key (read only): «hunter2»
access_key_ids = «['demo']»
Access Key ID: «demo»
Access Key Secret: «demo»
密码：«hunter2»
密钥为 «abc»
我的 token 是 «HEX40»
│ api_key        │ «abc»    │
| api_key        | «abc»    |
  api_key ............................... «abc»
""",
}

ORDINARY = r"""
{'loss': 0.4123, 'grad_norm': 1.2345678, 'learning_rate': 9.9e-06, 'num_tokens': 123456.0, 'mean_token_accuracy': 0.9312, 'epoch': 0.31}
step:100 - global_seqlen/min:12345.000 - timing_per_token_ms/generate:0.0123 - perf/total_num_tokens:1048576
step 1200/20000 | loss 1.2345 | lr 3.0e-4 | tokens/s 182345.1 | 2.31 s/it | mem 71.2GiB
[2026-12-21 10:20:30,123] [INFO] [engine.py:3214:_load_module_only] rank: 0 loading checkpoint: /mnt/afs/agent/ckpt/global_step1000
(TaskRunner pid=12345) {'actor_rollout_ref': {'model': {'path': '/mnt/afs/agent/models/demo-7b', 'trust_remote_code': True}}}
(WorkerDict pid=4242, ip=10.0.0.12) torch.Size([8, 4096, 32000]) dtype=torch.bfloat16 device=cuda:3
INFO 12-21 10:20:30 [metrics.py:481] Avg prompt throughput: 12345.6 tokens/s, Running: 98 reqs, GPU KV cache usage: 45.6%
Processed prompts:  45%|████▌     | 450/1000 [01:23<01:41,  5.41it/s, est. speed input: 1234.56 toks/s, output: 987.65 toks/s]
model-00001-of-00004.safetensors: 100%|██████████| 4.98G/4.98G [01:02<00:00, 79.8MB/s]
HEAD is now at HEX40 Fix token counting in the packed sampler
commit HEX40 (HEAD -> main, origin/main)
git revision HEX40, tokenizer revision HEX32
Digest: sha256:HEX64
HEX64  model.safetensors
HEX64
HEX40
HEX32
The tokenizer has new PAD/BOS/EOS tokens that differ from the model config. Updated tokens: {'bos_token_id': None, 'pad_token_id': 151643}.
Qwen2TokenizerFast(name_or_path='/mnt/afs/agent/models/demo-7b', special_tokens={'eos_token': '<|im_end|>', 'pad_token': '<|endoftext|>'})
"eos_token": "<|im_end|>",
bot_token = '<|python_tag|>', eot_token = '<|eot_id|>'
prompt_token_ids: [151644, 8948, 198] max_new_tokens=2048, stop_token_ids=[151645, 151643], token_type_ids=None, key_padding_mask=None
num_api_tokens=12345 total tokens: 99 session_key=worker-3 storage_key=agent/ckpt/x
Token indices sequence length is longer than the specified maximum sequence length for this model (9012 > 8192).
RuntimeError: Error(s) in loading state_dict for DemoForCausalLM: Missing key(s) in state_dict: "model.layers.0.self_attn.q_proj.weight", "model.layers.0.mlp.gate_proj.weight".
Unexpected key(s) in state_dict: "base_model.model.model.layers.31.self_attn.o_proj.lora_A.default.weight".
KeyError: 'model.layers.27.post_attention_layernorm.weight'
missing keys: ['lm_head.weight'], unexpected keys: []
dict_keys(['input_ids', 'attention_mask', 'position_ids', 'responses'])
size mismatch for model.embed_tokens.weight: copying a param with shape torch.Size([151936, 3584]) from checkpoint
data.prompt_key=problem data.reward_fn_key=data_source data.max_prompt_length=2048 data.train_batch_size=1024
reward_key=math_dapo sort_key=step1000 group_key=run_20261221_103045 metric_key=val/accuracy_at_16
run_key: 20261221_103045_demo7b_grpo_lr1e-5_bs512_seed42
key: agent/ckpt/global_step_200/model-00001-of-00004.safetensors
Uploading key agent/ckpt/global_step_200/actor/optim_world_size_8_rank_3.pt (4.2 GiB)
<Contents><Key>agent/ckpt/global_step_200/optim.pt</Key><Size>123</Size></Contents>
wandb: Currently logged in as: demo (demo-team). Use `wandb login --relogin` to force relogin
wandb: Syncing run agent-grpo-7b-s1
wandb: View run at https://wandb.ai/demo-team/agent/runs/3k2j9x8a
wandb: Paste an API key from your profile and hit enter, or press ctrl+c to quit:
wandb: ERROR api_key not configured (no-tty). call wandb.login(key=[your_api_key])
[rank0]:[W1221 10:20:30.123456789 ProcessGroupNCCL.cpp:1250] Warning: WARNING: destroy_process_group() was not called
[rank3]: torch.distributed.DistStoreError: wait timeout after 1800000ms, keys: /default_pg/0//worker/addr_3f2a
pt-abc12345-worker-0:1234:1234 [0] NCCL INFO Bootstrap : Using eth0:10.0.0.12<0>
pt-abc12345-worker-0:1234:5678 [3] NCCL INFO comm 0x55d1c8a4b2c0 rank 3 nranks 8 cudaDev 3 busId b8000000 - Init COMPLETE
torchrun --nnodes=1 --nproc_per_node=8 --rdzv_backend=c10d --rdzv_endpoint=localhost:29500 train.py --lr 1e-5 --seed 42
+ python3 -u -m verl.trainer.main_ppo algorithm.adv_estimator=grpo data.train_files=/mnt/afs/agent/data/train.parquet
  tokenizer_type .................................. HuggingFaceTokenizer
  tokenizer_model ................................. /mnt/afs/agent/models/demo-7b/tokenizer.model
  api_key ......................................... None
api_key: null
hub_token=<HUB_TOKEN>, push_to_hub_token=<PUSH_TO_HUB_TOKEN>, hub_private_repo=None, hub_strategy=every_save
Namespace(host=None, port=8000, api_key=None, ssl_keyfile=None, hf_token=None, enable_lora=False, seed=0)
{"api_key": null, "password": "", "token": false, "model": "demo-7b"}
unexpected kwargs: ['api_key', 'model', 'hub_token', 'seed']
OPENAI_API_KEY: not set
WANDB_API_KEY is not set, logging to tensorboard only
api_key is deprecated, use OPENAI_BASE_URL
LLMConfig(model='demo-7b', api_key=SecretStr('**********'), temperature=0.7)
wandb: Appending key for api.wandb.ai to your netrc file: /root/.netrc
Your token has been saved to /root/.cache/huggingface/token
['python', 'run.py', '--use-auth-token', '--pad-token', '<pad>', '--max-tokens', '100', '--password-stdin']
cat /run/secrets/password | docker login --username demo
grep: /run/secrets/password: Permission denied
cat: /etc/passwd: No such file or directory
Password for 'https://demo@git.example': |
Enter passphrase for key '/root/.ssh/id_ed25519': |
ssh -t login -p 2222 nvidia-smi
+ ossutil cp -r oss://demo-bucket/agent /mnt/afs/agent -j 8
+ ossutil ls -s oss://demo-bucket/
+ coscmd list -s agent
+ coscmd upload -r agent agent
+ mc cp -r aoss/demo-bucket/agent /mnt/afs/agent
+ mc alias set aoss
+ redis-cli -h 10.0.0.12 ping
+ swanlab login
mkdir -p login/demo mysql/data
api_key=None model=demo-7b lr=0.1
WANDB_API_KEY: not found in the environment
[{"name": "LR", "value": "1"}, {"name": "tokens", "value": "2"}]
| key            | value  |
tcp://pt-HEX32-worker-0:29500 is up
API_KEY_FILE=/run/secrets/key password_min_length=8 access_token_expires_in=3600 secret_name=demo
AWS_SHARED_CREDENTIALS_FILE=/mnt/afs/agent/aoss/credentials
Found credentials in shared credentials file: /mnt/afs/agent/aoss/credentials
private_key: /mnt/afs/agent/.ssh/id_ed25519
PWD=/workspace/agent
OLDPWD=/workspace
PATH=/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
NVIDIA_VISIBLE_DEVICES=GPU-UUID
HOSTNAME=pt-HEX32-worker-0
| N/A   41C    P0            312W /  700W |   71234MiB /  81559MiB |     98%      Default |
GPU-UUID, 98, 71234, 81559
Found cached dataset json (/root/.cache/huggingface/datasets/json/default-HEX32/0.0.0/HEX40)
Generating train split: 12345 examples [00:01, 9876.54 examples/s]
INFO:     10.0.0.12:54321 - "POST /v1/chat/completions HTTP/1.1" 200 OK
Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
tcp://10.0.0.12:29500 is up, contact demo@example.com
git clone git@git.example:demo/agent.git and https://git.example/demo/agent.git@v1.2
Cloning into 'agent' from https://demo-agent-builder@git.example/demo/agent.git
image registry.example:5000/lepton/pytorch:25.06-cu12.9@sha256:HEX64
docker run -u 1000:1000 --gpus all demo/agent:latest
  File "/mnt/afs/agent/code/train.py", line 123, in <module>
    loss = model(input_ids, attention_mask=mask, use_cache=False).loss
    items = sorted(items, key=lambda x: x[1], reverse=True)
torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.50 GiB. GPU 0 has a total capacity of 79.11 GiB
AssertionError: num_attention_heads must be divisible by num_key_value_heads (got 28 and 8)
PASS: test_reward (12 tests)
first_pass=0.51 second_pass=0.61 forward_pass: 0.123s backward_pass: 0.234s
epoch 3: perplexity=12.34 bits/token=1.23 token_acc=0.912 tokens=1.2e9
author: a secretary, monkey=1 hotkey=2 turkey: 3
secrets of good training: none here
key=value token=word keys=3 tokens=4096
no password; using the ssh agent, token; next step 12, the key; value pairs of the cache, lr=1e-4; key=layer.12; loss 0.31
cache hit rate 0.98 (key len 1234, value len 5678)
第 100 步 loss=0.51，本轮共 123456 个 token，密钥长度无关
密码: 无
<|im_start|>user What is 2+2?<|im_end|><|im_start|>assistant 4<|im_end|>
tensor([[-0.1234,  0.5678], [ 1.2345, -2.3456]], device='cuda:0', grad_fn=<AddBackward0>)
--key-file=/etc/ssl/server.key --token-budget=4096 --password-stdin
ssh-ed25519 public key fingerprint is SHA256:abc
debug1: identity file /root/.ssh/id_ecdsa_sk, ~/.ssh/id_ed25519 type -1, sk-ssh-ed25519-cert-v01@openssh.com
"""

# Long names in which no random string may be seen when they follow a word such as "key".
NAMES = """
Qwen2.5-7B-Instruct-GPTQ DeepSeek-R1-Distill-Qwen-7B Llama-3.1-8B-Instruct Qwen/Qwen2.5-Math-7B-PRM800K
deepseek-ai/DeepSeek-V3-Base BAAI/bge-reranker-v2-m3 openai/clip-vit-large-patch14-336 bigcode/starcoder2-15b-instruct
AutoModelForCausalLMWithValueHead Qwen2TokenizerFast BertForMaskedLM.from_pretrained T5ForConditionalGeneration
model.layers.0.self_attn.q_proj.weight base_model.model.model.layers.31.mlp.gate_proj.lora_B.default.weight
transformer.h.11.attn.c_attn.weight layers.0.block_sparse_moe.experts.7.w2.weight visual.blocks.31.attn.qkv.weight
optim_world_size_8_rank_3.pt model-00001-of-00004.safetensors events.out.tfevents.1734772830.host.1234.0
torch-2.5.1+cu124-cp312-cp312-manylinux1_x86_64.whl flash_attn-2.7.0.post2-py3-none-any.whl vllm-0.8.5.post1
lm_eval_v0.4.5_gsm8k_cot_llama NVIDIA-H100-80GB-HBM3 linux-image-5.15.0-91-generic x86_64-linux-gnu
demo7b_grpo_lr1e-5_bs512_ep3_seed42 qwen3-8b-dapo-lr2e-6-bs1024-kl0.05-s1-20261221_103045 20261221_103045_run
glm-4-9b-chat_opd_lr2e-4_global_step_5400_fsdp hh_rlhf_rank_0_orpo_gemma-2-9b-it_bs32 val-core/math_dapo/acc/mean@16
/mnt/afs/agent/ckpt/dapo-7b/global_step_200/actor runs/yi-9b-sft-n4-ep7/events agent/ckpt/x1/y2/model.bin
mnt/eval/H100SXM5 train/hub/a1b2c3d4 agent/runs/3k2j9x8a/ckpt/x1y2z3 agent-grpo-7b-s1-3k2j9x8a
wandb/run-20261221_102030-3k2j9x8a/files demo-team/agent/runs/3k2j9x8a
timing_s/update_actor_critic perf/max_memory_allocated_gb 1234567890123456789 2026-12-21T10:20:30.123456 0.12345678901234567
""".split()


def lines_of(text):
    return [fill(line) for line in text.strip("\n").split("\n")]


def masked(lines):
    """The lines of one log after masking."""
    masker = Masker()
    return [masker.line(line) for line in lines]


class MaskTests(unittest.TestCase):
    def test_secrets(self):
        for group, text in SECRETS.items():
            for line in lines_of(text):
                with self.subTest(group=group, line=line):
                    self.assertEqual(Masker().line(re.sub("[«»]", "", line)), re.sub("«[^»]*»", MASK, line))

    def test_ordinary_output(self):
        for line in lines_of(ORDINARY):
            with self.subTest(line=line):
                self.assertEqual(Masker().line(line), line)
        self.assertEqual(masked(lines_of(ORDINARY)), lines_of(ORDINARY))  # nor does one change the next

    def test_masked_lines_stay_as_they_are(self):
        for text in SECRETS.values():
            for line in lines_of(text):
                once = mask_line(re.sub("[«»]", "", line))
                with self.subTest(line=line):
                    self.assertEqual(mask_line(once), once)

    def test_random_strings_after_a_word(self):
        def missed(make):
            keys = [make(random_bytes(i)) for i in range(300)]
            return sum(k[1:] in mask_line("the token %s was used" % k) for k in keys)

        for chars in (32, 40, 64):
            self.assertEqual(missed(lambda b: b.hex()[:chars]), 0)
            self.assertEqual(missed(lambda b: b.hex().upper()[:chars]), 0)
            # A random string can look like words, but hardly ever does.
            self.assertLessEqual(missed(lambda b: base64.b64encode(b).decode()[:chars]), 6)
            self.assertLessEqual(missed(lambda b: base64.urlsafe_b64encode(b).decode()[:chars]), 6)
            self.assertLessEqual(missed(lambda b: base64.b32encode(b).decode()[:chars]), 6)

    def test_names_after_a_word(self):
        for name in NAMES:
            for line in ("key: " + name, "token=%s, x" % name, '{"key": "%s"}' % name, "the key %s was used" % name):
                with self.subTest(line=line):
                    self.assertEqual(mask_line(line), line)

    def test_values_that_are_none(self):
        for value in ("None", "null", '""', "''", "not set", "<HUB_TOKEN>", "***", "****abcd****"[:4], MASK, "[]", "{}",
                      "false", "未设置", "[REDACTED]", "/run/secrets/demo", "~/.config/demo/key", "./keys/demo.pem"):
            for line in ("api_key: %s" % value, "password=%s" % value, "f(password=%s, x=1)" % value):
                with self.subTest(line=line):
                    self.assertEqual(mask_line(line), line)

    def test_values_below_their_name(self):
        for lines, wanted in (
                (["Your token:", "", "  " + SAMPLES["HEX40"], "bye"], ["Your token:", "", "  " + MASK, "bye"]),
                (['"api_keys": [', '  "one",', '  "two"', "],", '"n": [', '  "x"'],
                 ['"api_keys": [', '  "%s",' % MASK, '  "%s"' % MASK, "],", '"n": [', '  "x"']),
                (["password: |", "  hunter2", "user: demo"], ["password: |", "  " + MASK, "user: demo"]),
                (["tokens:", "  - " + SAMPLES["HEX32"], "  - 12"], ["tokens:", "  - " + MASK, "  - 12"]),
                (['"api_keys": [', '"%s",' % SAMPLES["HFTOKEN"], '"one"', "]"],
                 ['"api_keys": [', '"%s",' % MASK, '"%s"' % MASK, "]"]),
                (["- name: HF_TOKEN", "  value: hunter2", "- name: LR", "  value: 1"],
                 ["- name: HF_TOKEN", "  value: " + MASK, "- name: LR", "  value: 1"]),
                (['  "name": "DB_PASSWORD",', '  "value": "correct horse"', "}", '  "value": "x"'],
                 ['  "name": "DB_PASSWORD",', '  "value": "%s"' % MASK, "}", '  "value": "x"'])):
            self.assertEqual(masked(lines), wanted)
        for lines in (["Password:", "ok"], ["tokens: [", "  1234,", "  5678", "]"], ["key:", "step", "done"],
                      ["commit:", SAMPLES["HEX40"]], ["name: HF_TOKEN", "LR: 1", "value: 3"]):
            self.assertEqual(masked(lines), lines)

    def test_hostile_lines_end(self):
        # Each of them would take minutes if a pattern went over the line again for every position.
        for unit in ("key=", "token ", "password=a ", "cookie: none ", "a://b:", "://", "://a@", "sk-a-", "eyJaaaaaaaa.",
                     "-----BEGIN ", "api_key=[", "\\", '"', "key" + "." * 50, "password is ", "('a.", " -u ab", "login a password ",
                     "key is is is ", "密码: ", "login a -p ", "password for a: ", "a/", "=", " "):
            line = unit * (MAX_RAW // len(unit.encode("utf-8")))
            text = LogText()
            text.feed(line.encode("utf-8") + b"\n" + line.encode("utf-8"))
            text.partial(True)
            self.assertEqual(text.since(0)["next"], 1)

    def test_addresses_are_looked_at_once(self):
        # A pattern that began again at every one of them took 20 ms for each of these lines.
        for line in ("://" * 2600, "://" * 2600 + "@", "x://demo:name/abc," * 440):
            took = []
            for _ in range(3):  # the quickest of them counts: a busy computer slows down some
                t = time.process_time()
                for _ in range(20):
                    mask_line(line)
                took.append(time.process_time() - t)
            self.assertLess(min(took), 0.2, line[:20])


def key_file(kind="PRIVATE KEY", width=64, size=1200, seed="key"):
    """The lines of something with the looks of a key file."""
    text = base64.b64encode(random_bytes(seed, size - 1)).decode()  # with one or two "=" at the end
    return (["-----BEGIN %s-----" % kind] + [text[i:i + width] for i in range(0, len(text), width)]
            + ["-----END %s-----" % kind])


OPENSSH = b"openssh-key-v1\0\0\0\0\4none\0\0\0\4none\0\0\0\0\0\0\0\1\0\0\0\x33\0\0\0\x0bssh-ed25519\0\0\0 "
NOISE = ["step 100 loss 0.5123 lr 1e-5", "[rank1] loading /mnt/afs/agent/ckpt/global_step1000", "", "{'loss': 0.4}",
         "torch.Size([8, 4096])", "saved to agent/ckpt/x.pt (%s)" % SAMPLES["HEX64"]]


class KeyBlockTests(unittest.TestCase):
    def check(self, lines, body, kept=()):
        """Nothing of ``body`` is left when ``lines`` were a log, and all of ``kept`` is."""
        text = LogText()
        text.feed(("\n".join(lines) + "\n").encode())
        out = text.since(0)["lines"]
        self.assertEqual(len(out), "\n".join(lines).count("\n") + 1)
        shown = "\n".join(out)
        key = "".join(body)
        left = {key[i:i + 8] for i in range(len(key) - 7)}
        self.assertEqual([part for part in left if part in shown and part.strip("A")], [])
        self.assertIn(MASK, shown)
        for line in kept:
            self.assertIn(line, out)

    def files(self):
        for kind, width in (("PRIVATE KEY", 64), ("RSA PRIVATE KEY", 64), ("OPENSSH PRIVATE KEY", 70),
                            ("ENCRYPTED PRIVATE KEY", 64), ("PGP PRIVATE KEY BLOCK", 64)):
            for size in (120, 1200, 1217, 1234):
                yield key_file(kind, width, size, kind)
        text = base64.b64encode(OPENSSH + random_bytes("openssh", 200)).decode()
        yield (["-----BEGIN OPENSSH PRIVATE KEY-----"] + [text[i:i + 70] for i in range(0, len(text), 70)]
               + ["-----END OPENSSH PRIVATE KEY-----"])

    def test_over_several_lines(self):
        for lines in self.files():
            body = lines[1:-1]
            self.check(NOISE + lines + NOISE, body, NOISE + [lines[0], lines[-1]])
            self.check(["    " + line for line in lines] + NOISE, body, NOISE)
            self.check(["[rank0] 2026-12-21 10:20:30 INFO " + line for line in lines] + NOISE, body, NOISE)
            self.check([line + "\r" for line in lines] + NOISE, body, NOISE)
            self.check(["+ echo '" + lines[0]] + body + [lines[-1] + "'"] + NOISE, body, NOISE)

    def test_other_processes_print_in_between(self):
        for lines in self.files():
            mixed = [x for i, line in enumerate(lines) for x in ["(pid=12) " + line] + NOISE[:i % 5]]
            self.check(mixed + NOISE, lines[1:-1], NOISE)

    def test_on_one_line(self):
        for lines in self.files():
            text = "\n".join(lines) + "\n"
            body = lines[1:-1]
            self.check([json.dumps({"private_key": text, "user": "demo"})] + NOISE, body, NOISE)
            self.check([json.dumps({"data": text, "user": "demo"})] + NOISE, body, NOISE)
            self.check([repr(text.encode()) + " and " + repr({"x": text})] + NOISE, body, NOISE)
        self.assertEqual(masked([json.dumps({"data": "\n".join(key_file()), "user": "demo"})]),
                         ['{"data": "-----BEGIN PRIVATE KEY-----%s-----END PRIVATE KEY-----", "user": "demo"}' % MASK])

    def test_in_base64(self):
        text = base64.b64encode("\n".join(key_file()).encode()).decode()
        self.assertEqual(masked(["cert " + text + " end"]), ["cert %s end" % MASK])

    def test_log_that_starts_inside(self):
        for lines in self.files():
            if len(lines) > 6:
                self.check(lines[1:] + NOISE, lines[1:-1], NOISE)
                self.check(lines[3:] + NOISE, lines[3:-1], NOISE)

    def test_missing_end(self):
        lines = key_file()
        out = masked(lines[:-1] + NOISE * 10)
        self.assertEqual(out[len(lines) - 1:], NOISE * 10)

    def test_short_last_line(self):
        lines = key_file(size=100)[:2] + ["Zx9kQw=", "-----END PRIVATE KEY-----", "Zx9kQw="]
        for prefix in ("", "  ", "[rank0] "):
            self.assertEqual(masked([prefix + line for line in lines]),
                             [prefix + line for line in (lines[0], MASK, MASK, lines[3], lines[4])])
        self.assertEqual(masked([lines[0], lines[1], "[rank0] Zx9kQw=="])[-1], "[rank0] " + MASK)

    def test_blank_lines(self):
        body = key_file()
        spread = [line for part in body for line in (part, "")]
        self.check(spread, body[1:-1], [body[0], body[-1]])
        with mock.patch.object(logs, "mask_line", wraps=mask_line) as looked_at:
            self.assertEqual(masked(["", "  ", "\t"] * 100), ["", "  ", "\t"] * 100)
            self.assertEqual(looked_at.call_count, 0)
        # They count as lines without a part of the key, after which a block is over.
        for lines, wanted in ((10, MASK), (30, SAMPLES["BASE40"])):
            self.assertEqual(masked([body[0]] + [""] * lines + [SAMPLES["BASE40"]])[-1], wanted)

    def test_a_block_without_an_end_is_over_at_some_time(self):
        for lines, wanted in ((10, MASK), (30, SAMPLES["BASE40"])):
            log = ["it begins with -----BEGIN PRIVATE KEY-----"] + ["step"] * lines + [SAMPLES["BASE40"]]
            self.assertEqual(masked(log), log[:-1] + [wanted])

    def test_a_message_that_only_quotes_the_beginning(self):
        lines = ["ValueError: the key must start with -----BEGIN RSA PRIVATE KEY----- and end with a newline"] + NOISE * 5
        self.assertEqual(masked(lines), lines)

    def test_after_the_end(self):
        lines = key_file() + ["done", SAMPLES["BASE40"], "ok"]
        self.assertEqual(masked(lines)[-3:], lines[-3:])


def feed(*parts):
    text = LogText()
    for part in parts:
        text.feed(part)
    return text


class TextTests(unittest.TestCase):
    def lines(self, data):
        return feed(data).since(0)["lines"]

    def test_lines(self):
        self.assertEqual(self.lines(b"one\r\ntwo\n\n  three\t3  \nfour"), ["one", "two", "", "  three\t3  "])
        self.assertEqual(self.lines("第一行\n".encode()), ["第一行"])

    def test_terminal_sequences(self):
        for raw, wanted in (
                (b"\x1b[31mred\x1b[0m and \x1b[1;38;5;12mblue\x1b[m", "red and blue"),
                (b"\x1b]0;title\x07text", "text"),
                (b"\x1b]8;;https://a.example\x1b\\link\x1b]8;;\x1b\\", "link"),
                (b"\x1b[2K\x1b[1Aup", "up"),
                (b"\x1b(Bplain\x1b[?25l", "plain"),
                (b"a\x00b\x08c\x7fd\x0be", "abcde"),
                ("a\u009bb\u0085c\u2028d\u202ee\u2066f\ufeffg".encode(), "abcdefg")):
            self.assertEqual(self.lines(raw + b"\n"), [wanted])

    def test_progress_bars(self):
        for raw, wanted in ((b"10%\r20%\r100%\n", "100%"),
                            (b"\r10%\r100%\r\n", "100%"),
                            (b"10%\r100%\r      \r\n", "100%"),
                            (b"10%\r\x1b[K100%\r\x1b[K\n", "100%"),
                            (b"\r\r\r\n", "")):
            self.assertEqual(self.lines(raw), [wanted])

    def test_a_secret_in_an_earlier_state_is_gone(self):
        self.assertEqual(self.lines(b"password=hunter2\rdone\n"), ["done"])

    def test_colours_do_not_hide_a_secret(self):
        self.assertEqual(self.lines(b"pass\x1b[1mword=\x1b[0mhun\x1b[31mter2\n"), ["password=" + MASK])
        self.assertEqual(self.lines("pass\u200fword=hunter2\n".encode()), ["password=" + MASK])

    def test_bytes_that_are_no_text(self):
        self.assertEqual(self.lines(b"a\xff\xfeb\n\xe4\xbd\n"), ["a\ufffd\ufffdb", "\ufffd"])

    def test_long_lines(self):
        self.assertEqual(self.lines(b"x" * MAX_CHARS + b"\n"), ["x" * MAX_CHARS])
        for n in (MAX_CHARS + 1, MAX_RAW + 1, 3 * MAX_RAW):
            self.assertEqual(self.lines(b"x" * n + b"\n"), ["x" * (MAX_CHARS - 1) + "…"])
        line = self.lines(b"password=" + b"hunter2" * MAX_RAW + b"\nnext\n")
        self.assertEqual(line, ["password=" + MASK, "next"])
        # A key that is still going on where the line is cut.
        start = "x" * (MAX_CHARS - 20) + " token "
        self.assertEqual(self.lines((start + SAMPLES["HEX64"] + "\n").encode()), [start + MASK])
        # The states of a bar without an end of line do not add up.
        text = feed(*[b"\r%d%% " % i + b"." * 100 for i in range(3000)])
        self.assertLessEqual(len(text._rest), MAX_RAW)
        text.feed(b"\r100%\n")
        self.assertEqual(text.since(0)["lines"], ["100%"])

    def test_it_does_not_matter_how_the_text_comes(self):
        lines = lines_of("\n".join(SECRETS.values()))[:60] + key_file(size=200) + lines_of(ORDINARY)[:20]
        data = re.sub("[«»]", "", "\n".join(lines) + "\nbar 1\rbar 2\r\nend\n").encode()
        whole = self.lines(data)
        self.assertEqual(len(whole), data.count(b"\n"))
        for size in (1, 7, 1000):
            text = feed(*[data[i:i + size] for i in range(0, len(data), size)])
            self.assertEqual(text.since(0)["lines"], whole)

    def test_numbers(self):
        text = feed(b"".join(b"%d\n" % i for i in range(1200)))
        first = text.since(0)
        self.assertEqual((first["first"], first["next"], first["dropped"]), (0, READ_LINES, 0))
        self.assertEqual(first["lines"], [str(i) for i in range(READ_LINES)])
        self.assertEqual(text.since(1190), {"first": 1190, "next": 1200, "dropped": 0,
                                            "lines": [str(i) for i in range(1190, 1200)]})
        self.assertEqual(text.since(1200), {"first": 1200, "next": 1200, "dropped": 0, "lines": []})
        self.assertEqual(text.since(5000), {"first": 1200, "next": 1200, "dropped": 0, "lines": []})
        self.assertEqual(LogText().since(0), {"first": 0, "next": 0, "dropped": 0, "lines": []})

    def test_only_the_last_lines_are_kept(self):
        text = feed(b"".join(b"%d\n" % i for i in range(MAX_LINES + 10)))
        self.assertEqual(len(text._lines), MAX_LINES)
        got = text.since(3)
        self.assertEqual((got["first"], got["dropped"], got["lines"][0]), (10, 7, "10"))
        self.assertEqual(text.since(10)["dropped"], 0)

    def test_memory_is_limited(self):
        line = "长" * (MAX_CHARS - 10)  # three bytes each
        text = LogText()
        for i in range(400):
            text.feed(("%d %s\n" % (i, line)).encode())
        held = sum(len(kept.encode()) + 1 for kept in text._lines)
        self.assertEqual(held, text._bytes)
        self.assertLessEqual(held, MAX_BYTES)
        self.assertGreater(held, MAX_BYTES - 4 * MAX_CHARS)
        self.assertEqual(text.first + len(text._lines), 400)
        self.assertEqual(text.since(399)["lines"], ["399 " + line])


class PartialTests(unittest.TestCase):
    """The line that is still being written."""

    def test_bar(self):
        text = feed(b"start\n 10%|#    | 1/10\r 20%|##   | 2/10")
        self.assertEqual(text.partial(False), " 10%|#    | 1/10")  # the second state may go on
        self.assertEqual(text.partial(True), " 20%|##   | 2/10")
        text.feed(b"\r")
        self.assertEqual(text.partial(False), " 20%|##   | 2/10")
        self.assertEqual(text.since(0)["lines"], ["start"])
        text.feed(b"\n")
        self.assertIsNone(text.partial(True))
        self.assertEqual(text.since(1)["lines"], [" 20%|##   | 2/10"])

    def test_bar_that_goes_on_for_long(self):
        text = LogText()
        for i in range(30):  # more than MAX_RAW without an end of the line
            text.feed(b"".join(b"%d/30000\r" % (1000 * i + n) for n in range(1000)))
            self.assertEqual(text.partial(False), "%d/30000" % (1000 * i + 999))
            self.assertLessEqual(len(text._rest), MAX_RAW)
        text.feed(b"30000/30")
        self.assertEqual(text.partial(False), "29999/30000")

    def test_text_without_an_end(self):
        text = feed(b"Proceed? [y/N] ")
        self.assertIsNone(text.partial(False))
        self.assertEqual(text.partial(True), "Proceed? [y/N] ")
        for data in (b"", b"\n", b"x\n", b"   ", b"\r\r"):
            self.assertIsNone(feed(data).partial(True))

    def test_no_beginning_of_a_secret(self):
        """At no moment does the unfinished line show a part of a secret."""
        for text in SECRETS.values():
            for marked in lines_of(text):
                line = re.sub("[«»]", "", marked)
                for m in re.finditer("«([^»]*)»", marked):
                    secret = m.group(1)
                    start = len(re.sub("[«»]", "", marked[:m.start()]))
                    for n in range(4, len(secret) + 1):
                        for end in ("", "\r"):
                            shown = feed((line[:start + n] + end).encode()).partial(True) or ""
                            if secret[:4] in line[:start]:
                                continue
                            self.assertNotIn(secret[:4], shown, line[:start + n])

    def test_nothing_inside_a_key(self):
        lines = key_file(size=300)
        data = ("\n".join(lines) + "\n").encode()
        for n in range(len(lines[0]) + 1, len(data) - len(lines[-1]) - 1):
            self.assertIsNone(feed(data[:n]).partial(True))
        line = json.dumps({"x": "\n".join(lines)}).encode()
        for n in range(line.index(b"KEY-----") + 8, line.index(b"-----END")):
            self.assertEqual(feed(line[:n]).partial(True), '{"x": "-----BEGIN PRIVATE ')

    def test_no_beginning_of_a_value_below_its_name(self):
        for text in ("Your token:\n  " + SAMPLES["HEX40"][:12], "- name: HF_TOKEN\n  value: hun", 'api_keys: [\n  "hun'):
            shown = feed(text.encode()).partial(True) or ""
            self.assertNotIn(text.split()[-1].strip('"'), shown)

    def test_it_does_not_change_what_comes(self):
        lines = key_file(size=300) + ["api_keys: [", '  "one",', "  2", "]"]
        lines[1:1] = ["a line of another process between BEGIN and the key"]
        lines[2:4] = ["(pid=12) " + line for line in lines[2:4]]
        text = LogText()
        for c in ("\n".join(lines) + "\n").encode():
            text.feed(bytes([c]))
            text.partial(True)
        self.assertEqual(text.since(0)["lines"], masked(lines))

    def test_end_of_the_log(self):
        text = feed(b"one\ntwo")
        text.finish(whole=True)
        text.finish(whole=True)
        self.assertEqual(text.since(0)["lines"], ["one", "two"])
        blank = feed(b"one\n  ")
        blank.finish(whole=True)
        self.assertEqual(blank.since(0)["lines"], ["one"])
        self.assertIsNone(text.partial(True))
        cut = feed(b"one\nand " + SAMPLES["HFTOKEN"][:9].encode())
        cut.finish(whole=False)
        self.assertEqual(cut.since(0)["lines"], ["one", "and "])


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeStream:
    """What Sco.stream_logs returns, with the answers of ``read`` prepared. After a text the next
    one takes a moment to come."""

    def __init__(self):
        self.answers = []
        self.closed = 0
        self._came = False

    def read(self, timeout=0.0, limit=None):
        answer = self.answers.pop(0) if self.answers and not self._came else None
        self._came = bool(answer) and not isinstance(answer, Exception)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self):
        self.closed += 1


class FakeSco:
    def __init__(self):
        self.calls = []
        self.streams = []
        self.error = None

    def stream_logs(self, workspace, name):
        self.calls.append((workspace, name))
        if self.error:
            raise self.error
        self.streams.append(FakeStream())
        return self.streams[-1]


class Config:
    def __init__(self):
        self.values = {"logs": {"enabled": True}, "workspace": "demo-ws", "user_name": "L900000001"}

    def get(self):
        return self.values


def job(name, **more):
    return dict({"name": name, "uid": "uid-" + name, "created": "2026-12-21T10:00:00Z", "phase": "running",
                 "mine": True}, **more)


WALL = 1796600000.0  # what the clock on the wall shows more than the other one


class ManagerCase(unittest.TestCase):
    def setUp(self):
        self.clock, self.cfg, self.sco = Clock(), Config(), FakeSco()
        self.jobs = [job("pt-abc12345"), job("pt-abc12346"), job("pt-abc12347"),
                     job("pt-queued00", phase="queued"), job("pt-other000", mine=False)]
        self.manager = LogManager(self.cfg, self.sco, lambda: self.jobs, clock=self.clock,
                                  wall=lambda: WALL + self.clock.now)

    def opened(self, name, *answers):
        """The number of a log that was opened, with what its stream is going to say."""
        sid = self.manager.open(name)["id"]
        self.sco.streams[-1].answers = list(answers)
        return sid

    def refused(self, status, kind, call, *args):
        with self.assertRaises(LogError) as caught:
            call(*args)
        self.assertEqual((caught.exception.status, caught.exception.kind), (status, kind))
        self.assertTrue(caught.exception.message)
        return caught.exception.message


class ManagerTests(ManagerCase):
    def test_open(self):
        got = self.manager.open("pt-abc12345")
        self.assertEqual(sorted(got), ["id", "name", "state", "until"])
        self.assertEqual((got["name"], got["state"], got["until"]), ("pt-abc12345", "opening", None))
        self.assertRegex(got["id"], r"^[0-9a-f]{16}$")
        self.assertEqual(self.sco.calls, [("demo-ws", "pt-abc12345")])
        self.assertNotEqual(self.manager.open("pt-abc12346")["id"], got["id"])

    def test_read(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.assertEqual(self.manager.read(sid, 0), {
            "id": sid, "state": "opening", "error": None, "until": None, "first": 0, "next": 0, "lines": [],
            "dropped": 0, "partial": None})
        stream = self.sco.streams[0]
        stream.answers = [b"one\ntwo\n50%\r60%", None, b"\n"]
        got = self.manager.read(sid, 0)
        self.assertEqual((got["state"], got["lines"], got["next"], got["partial"]), ("live", ["one", "two"], 2, "50%"))
        self.clock.now += REST
        got = self.manager.read(sid, got["next"])
        self.assertEqual((got["state"], got["lines"], got["next"], got["partial"]), ("live", [], 2, "60%"))
        got = self.manager.read(sid, got["next"])
        self.assertEqual((got["lines"], got["next"], got["partial"]), (["60%"], 3, None))
        self.assertEqual(self.manager.read(sid, 1)["lines"], ["two", "60%"])  # another page can ask again
        json.dumps(got)

    def test_odd_line_numbers(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.sco.streams[0].answers = [b"one\ntwo\n"]
        for after in (None, "", "0", "x", -5, [], float("nan"), float("inf"), {}):
            self.assertEqual(self.manager.read(sid, after)["lines"], ["one", "two"])
        self.assertEqual(self.manager.read(sid, "1")["lines"], ["two"])
        self.assertEqual(self.manager.read(sid, 10 ** 30)["lines"], [])

    def test_only_running_jobs_of_mine(self):
        for name in ("pt-queued00", "pt-other000", "pt-unknown0", "", None, ["pt-abc12345"], "--debug"):
            self.refused(404, "not_found", self.manager.open, name)
        self.assertEqual(self.sco.calls, [])

    def test_two_at_most(self):
        first, second = self.opened("pt-abc12345", b"one\n"), self.opened("pt-abc12346")
        self.clock.now += 1
        self.manager.read(first)
        third = self.manager.open("pt-abc12347")["id"]  # nobody has read the second one for longest
        self.assertEqual([s.closed for s in self.sco.streams], [0, 1, 0])
        got = self.manager.read(second, 7)
        self.assertIn("2", got.pop("error"))
        self.assertEqual(got, {"id": second, "state": "closed", "until": None, "first": 7, "next": 7, "lines": [],
                               "dropped": 0, "partial": None})
        self.assertEqual(self.manager.read(first)["lines"], ["one"])
        self.assertEqual(self.manager.read(third)["state"], "opening")
        self.clock.now += 1
        self.manager.read(third)
        again = self.manager.open("pt-abc12346")["id"]  # its reader wants it back
        self.assertEqual([self.manager.read(sid)["state"] for sid in (first, second, third, again)],
                         ["closed", "closed", "opening", "opening"])
        self.assertEqual(len(self.manager._sessions), 2)
        self.assertEqual(self.manager.close(second), {"ok": True})

    def test_many_that_are_opened_one_after_the_other(self):
        self.jobs = [job("pt-abc%05d" % i) for i in range(50)]
        ids = [self.manager.open(j["name"])["id"] for j in self.jobs]
        self.assertEqual([s.closed for s in self.sco.streams], [1] * 48 + [0, 0])
        self.assertEqual([self.manager.read(sid)["state"] for sid in ids[-22:]], ["closed"] * 20 + ["opening"] * 2)
        self.refused(404, "closed", self.manager.read, ids[0])  # that is long ago

    def test_one_that_does_not_open_takes_no_place(self):
        ids = [self.manager.open(name)["id"] for name in ("pt-abc12345", "pt-abc12346")]
        self.sco.error = ScoError("missing", "nope")
        self.refused(502, "missing", self.manager.open, "pt-abc12347")
        self.assertEqual([self.manager.read(sid)["state"] for sid in ids], ["opening", "opening"])

    def test_closed_while_it_is_read(self):
        """The stream ends when its log is closed. That is not the end of the run."""
        def read_while(close):
            sid = self.manager.open("pt-abc12345")["id"]
            other = threading.Thread(target=close, args=(sid,))

            def read(timeout=0.0, limit=None):
                other.start()  # it waits for this reader, but the log is out of the list before that
                while sid in self.manager._sessions:
                    time.sleep(0.001)
                return b""
            self.sco.streams[-1].read = read
            try:
                return self.manager.read(sid)
            finally:
                other.join(10)
                self.assertFalse(other.is_alive())

        self.refused(404, "closed", read_while, self.manager.close)
        self.manager.open("pt-abc12346")
        self.clock.now += 1
        self.manager.open("pt-abc12346")
        self.clock.now -= 1  # the other one was read later
        self.assertEqual(read_while(lambda sid: self.manager.open("pt-abc12347"))["state"], "closed")

    def test_open_again_is_the_same_log(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.sco.streams[0].answers = [b"one\n"]
        self.manager.read(sid)
        self.clock.now += IDLE - 1
        self.assertEqual(self.manager.open("pt-abc12345"), {"id": sid, "name": "pt-abc12345", "state": "live", "until": None})
        self.assertEqual(len(self.sco.calls), 1)
        self.clock.now += IDLE - 1
        self.assertEqual(self.manager.read(sid)["lines"], ["one"])  # the time began again
        self.jobs[0] = job("pt-abc12345", uid="uid-another-run")
        self.assertNotEqual(self.manager.open("pt-abc12345")["id"], sid)

    def test_end(self):
        sid = self.manager.open("pt-abc12345")["id"]
        stream = self.sco.streams[0]
        stream.answers = [b"one\ntwo", b"", b"never\n"]
        self.assertEqual(self.manager.read(sid)["state"], "live")
        got = self.manager.read(sid)
        self.assertEqual((got["state"], got["error"], got["lines"], got["partial"]), ("ended", None, ["one", "two"], None))
        self.assertEqual(got["until"], WALL + 1000)
        self.assertTrue(stream.closed)
        self.clock.now += 1
        self.assertEqual(self.manager.read(sid), got)  # and stays so
        self.assertNotEqual(self.manager.open("pt-abc12345")["id"], sid)

    def test_a_flood_is_read_in_pieces(self):
        data = b"".join(b"%d\n" % i for i in range(60000))
        come, sid = threading.Event(), self.manager.open("pt-abc12345")["id"]

        def run(on_text, stopped):
            on_text(data)
            come.set()
        session = self.manager._sessions[sid]
        session.stream = LogStream(run)
        self.assertTrue(come.wait(10))
        with mock.patch.object(logs, "WORK", 0):  # it answers after the first piece, and goes on with the next
            for n in (1, 2):
                got = self.manager.read(sid)
                seen = session.text.first + len(session.text._lines)
                self.assertEqual((got["state"], seen), ("live", data[:n * logs.PIECE].count(b"\n")))
        session.stream._thread.join(10)
        with mock.patch.object(logs, "WORK", 60):  # with more time everything that is there
            got = self.manager.read(sid, 59999)
        self.assertEqual((got["state"], got["lines"]), ("ended", ["59999"]))

    def test_the_end_is_told_with_the_last_line(self):
        for last in (b"", ScoError("network", "nope")):
            sid = self.opened("pt-abc12345", b"".join(b"%d\n" % i for i in range(1200)), last)
            self.manager.read(sid)
            got, states = {"next": 0}, []
            while len(states) < 3:
                got = self.manager.read(sid, got["next"])
                states.append((got["state"], got["error"], got["until"], len(got["lines"])))
            self.assertEqual(states, [("live", None, None, 500), ("live", None, None, 500),
                                      ("ended" if last == b"" else "error", None if last == b"" else "平台出错了：nope",
                                       WALL + 1000, 200)])

    def test_a_log_that_is_over_takes_no_place(self):
        over = self.opened("pt-abc12345", b"")
        self.manager.read(over)
        self.manager.open("pt-abc12346")
        self.manager.open("pt-abc12347")
        self.assertEqual([s.closed for s in self.sco.streams], [1, 0, 0])
        self.assertEqual(self.manager.read(over)["state"], "ended")

    def test_job_that_is_over(self):
        sid = self.manager.open("pt-abc12345")["id"]
        stream = self.sco.streams[0]
        stream.answers = [b"one\n"]
        self.manager.read(sid)
        self.clock.now += IDLE - 1  # a long silence, then the job fails
        self.jobs = []
        self.assertEqual(self.manager.read(sid)["state"], "live")
        self.clock.now += QUIET - 1
        self.assertEqual(self.manager.read(sid)["state"], "live")
        stream.answers = [b"Traceback\n"]  # the reason comes last
        self.clock.now += 1
        self.assertEqual(self.manager.read(sid)["state"], "live")
        self.clock.now += QUIET - 0.1
        self.assertEqual(self.manager.read(sid)["state"], "live")
        self.clock.now += 0.2
        got = self.manager.read(sid)
        self.assertEqual((got["state"], got["lines"]), ("ended", ["one", "Traceback"]))
        self.assertTrue(stream.closed)

    def test_another_run_with_the_same_name_does_not_count(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.jobs = [job("pt-abc12345", uid="uid-another-run")]
        for state in ("opening", "ended"):
            self.clock.now += QUIET
            self.assertEqual(self.manager.read(sid)["state"], state)

    def test_job_that_is_missing_for_a_moment(self):
        sid = self.manager.open("pt-abc12345")["id"]
        jobs = self.jobs
        for _ in range(3):
            for self.jobs in ([], jobs):
                self.clock.now += QUIET
                self.assertEqual(self.manager.read(sid)["state"], "opening")

    def test_silence_of_a_running_job_is_no_end(self):
        sid = self.manager.open("pt-abc12345")["id"]
        for _ in range(100):
            self.clock.now += IDLE - 1
            self.assertEqual(self.manager.read(sid)["state"], "opening")

    def test_the_jobs_are_only_looked_at_after_a_silence(self):
        asked = []
        self.manager.jobs = lambda: asked.append(1) or self.jobs
        sid = self.manager.open("pt-abc12345")["id"]
        self.sco.streams[0].answers = [b"one\n", None]
        for _ in range(5):
            self.manager.read(sid)
        self.assertEqual(len(asked), 1)
        self.clock.now += QUIET
        self.assertEqual(self.manager.read(sid)["state"], "live")
        self.assertEqual(len(asked), 2)

    def test_error(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.sco.streams[0].answers = [b"one\ntoken " + SAMPLES["HEX40"][:9].encode(),
                                       ScoError("auth", "denied, token=" + SAMPLES["HEX40"])]
        self.manager.read(sid)
        got = self.manager.read(sid)
        self.assertEqual((got["state"], got["error"]), ("error", "平台不认这个 AccessKey：denied, token=" + MASK))
        self.assertEqual(got["lines"], ["one", "token "])  # what came last may be a part of a secret
        self.assertTrue(self.sco.streams[0].closed)

    def test_error_at_the_start(self):
        for kind, status, why in (("not_found", 404, "平台上没有这个任务"), ("timeout", 502, "连不上平台，检查网络"),
                                  ("bad_input", 502, "平台出错了")):
            self.sco.error = ScoError(kind, "nope")
            self.assertEqual(self.refused(status, kind, self.manager.open, "pt-abc12345"), why + "：nope")
        self.assertEqual(self.manager._sessions, {})

    def test_nobody_reads(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.clock.now += IDLE - 0.1
        self.manager.read(sid)
        self.clock.now += IDLE
        other = self.manager.open("pt-abc12346")["id"]
        self.assertEqual(self.sco.streams[0].closed, 1)
        self.refused(404, "closed", self.manager.read, sid)
        self.clock.now += IDLE
        self.refused(404, "closed", self.manager.read, other)

    def test_sweep(self):
        self.manager.open("pt-abc12345")
        second = self.manager.open("pt-abc12346")["id"]
        self.assertIs(self.manager.sweep(), self.cfg.values)
        self.clock.now += IDLE - 1
        self.manager.read(second)
        self.clock.now += 1
        self.manager.sweep()  # nobody has read the first one, and no request has come since
        self.assertEqual((list(self.manager._sessions), [s.closed for s in self.sco.streams]), ([second], [1, 0]))
        for change in ({"workspace": "demo-ws-2"}, {"user_name": "L900000002"}, {"logs": {"enabled": False}}):
            self.manager.sweep()
            self.assertEqual(len(self.manager._sessions), 1)
            self.cfg.values = dict(self.cfg.values, **change)
            self.manager.sweep()
            self.assertEqual((self.manager._sessions, self.sco.streams[-1].closed), ({}, 1), change)
            if "logs" not in change:
                self.manager.open("pt-abc12345")

    def test_close(self):
        sid = self.manager.open("pt-abc12345")["id"]
        for odd in ("", None, "nope", [], {}):
            self.assertEqual(self.manager.close(odd), {"ok": True})
            self.refused(404, "closed", self.manager.read, odd)
        self.assertEqual(self.sco.streams[0].closed, 0)
        self.manager.close(sid)
        self.manager.close(sid)
        self.assertEqual(self.sco.streams[0].closed, 1)
        self.refused(404, "closed", self.manager.read, sid)

    def test_close_all(self):
        self.manager.open("pt-abc12345")
        self.manager.open("pt-abc12346")
        self.manager.close_all()
        self.assertEqual([s.closed for s in self.sco.streams], [1, 1])
        self.assertEqual(self.manager._sessions, {})

    def test_switched_off(self):
        sid = self.manager.open("pt-abc12345")["id"]
        self.cfg.values = dict(self.cfg.values, logs={"enabled": False})
        self.refused(409, "disabled", self.manager.read, sid)
        self.assertEqual(self.sco.streams[0].closed, 1)
        self.refused(409, "disabled", self.manager.open, "pt-abc12345")
        self.assertEqual(len(self.sco.calls), 1)
        self.assertEqual(self.manager.close(sid), {"ok": True})

    def test_another_account(self):
        for key, value in (("workspace", "demo-ws-2"), ("user_name", "L900000002")):
            sid = self.manager.open("pt-abc12345")["id"]
            self.cfg.values = dict(self.cfg.values, **{key: value})
            self.refused(404, "closed", self.manager.read, sid)
            self.assertEqual(self.sco.streams[-1].closed, 1)

    def test_nothing_of_it_is_logged(self):
        secret = "hunter2-" + SAMPLES["HEX40"]
        with self.assertLogs("scpanel", logging.DEBUG) as caught:
            sid = self.manager.open("pt-abc12345")["id"]
            self.sco.streams[0].answers = [("a line\npassword=%s\n" % secret).encode(), ScoError("auth", "bad " + secret)]
            self.manager.read(sid)
            self.manager.read(sid)
            self.manager.close(sid)
        self.assertEqual(len(caught.records), 1)
        self.assertNotIn("hunter2", "".join(caught.output))
        self.assertNotIn("a line", "".join(caught.output))

    def test_from_many_threads(self):
        data = b"".join(b"%d\n" % i for i in range(3000))
        errors = []

        def reader():
            try:
                sid, after, lines = self.manager.open("pt-abc12345")["id"], 0, []
                for _ in range(1000):  # more than enough
                    got = self.manager.read(sid, after)
                    lines += got["lines"]
                    after = got["next"]
                if lines != [str(i) for i in range(3000)]:
                    errors.append("wrong lines")
            except Exception as e:
                errors.append(repr(e))

        self.manager.open("pt-abc12345")
        self.sco.streams[0].answers = [data[i:i + 100] for i in range(0, len(data), 100)]
        threads = [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.sco.calls), 1)


class TailTests(ManagerCase):
    """What stays of the logs whose run is over."""

    def round(self, *ended):
        """The jobs are listed again, without those that ended."""
        self.jobs = [j for j in self.jobs if j["name"] not in ended]
        self.manager.after_round(WALL + self.clock.now)

    def end(self, name, *answers):
        """The log of a run that ends while somebody reads it."""
        sid = self.opened(name, *answers)
        self.manager.read(sid)
        self.manager.read(sid)
        self.round(name)
        for _ in range(2):
            self.clock.now += QUIET
            got = self.manager.read(sid)
        self.assertEqual(got["state"], "ended")
        return got

    def test_last_lines_of_a_run_that_is_over(self):
        was = self.end("pt-abc12345", b"".join(b"%d\n" % i for i in range(350)), b"Traceback\nKilled")
        self.assertEqual((len(was["lines"]), was["until"]), (352, WALL + 1010))
        for later in (0, IDLE, 86400):  # as long as the panel runs, for every page that asks
            self.clock.now += later
            self.round()
            opened = self.manager.open("pt-abc12345")
            self.assertEqual((opened["name"], opened["state"], opened["until"]), ("pt-abc12345", "ended", WALL + 1010))
            got = self.manager.read(opened["id"], 0)
            self.assertEqual(got, {
                "id": opened["id"], "state": "ended", "error": None, "until": WALL + 1010, "first": 152, "next": 352,
                "lines": [str(i) for i in range(152, 350)] + ["Traceback", "Killed"], "dropped": 152, "partial": None})
            self.assertEqual(self.manager.read(opened["id"], 351)["lines"], ["Killed"])
            self.assertEqual(self.manager.read(opened["id"], 10 ** 30)["lines"], [])
            self.assertEqual(self.manager.close(opened["id"]), {"ok": True})
        self.assertEqual(len(self.sco.calls), 1)

    def test_every_other_run_that_is_over_is_refused(self):
        self.end("pt-abc12345", b"one\n")
        self.opened("pt-abc12346")  # it was open, but had not said anything
        self.jobs = []
        for name in ("pt-abc12346", "pt-abc12347", "pt-other000", None, ["pt-abc12345"]):
            self.refused(404, "not_found", self.manager.open, name)

    def test_a_log_that_was_closed_before_the_end(self):
        sid = self.opened("pt-abc12345", b"one\n")
        self.manager.read(sid)
        self.manager.close(sid)
        self.round()
        self.assertEqual(len(self.manager._tails), 1)  # the run may be over: the list is behind
        self.clock.now += logs.LATE
        self.round()
        self.assertEqual(self.manager._tails, {})  # it is not
        self.round("pt-abc12345")
        self.refused(404, "not_found", self.manager.open, "pt-abc12345")

    def test_a_log_that_was_closed_right_after_the_end(self):
        """The page is closed before the panel knows that the run is over."""
        sid = self.opened("pt-abc12345", b"one\nKilled")
        self.manager.read(sid)
        self.manager.close(sid)
        self.clock.now += 600  # rounds can be that rare
        self.manager.after_round(WALL + 1000)  # one that failed: the jobs are those of before
        self.manager.after_round(None)
        self.round("pt-abc12345")
        got = self.manager.read(self.manager.open("pt-abc12345")["id"])
        self.assertEqual((got["state"], got["lines"], got["until"]), ("ended", ["one", "Killed"], WALL + 1000))

    def test_nobody_reads_when_the_run_ends(self):
        self.manager.read(self.opened("pt-abc12345", b"one\n"))
        self.clock.now += IDLE
        self.round("pt-abc12345")
        self.assertEqual(self.sco.streams[0].closed, 1)
        opened = self.manager.open("pt-abc12345")
        self.assertEqual((opened["state"], opened["until"]), ("ended", WALL + 1000))

    def test_a_log_that_breaks_off_when_the_run_ends(self):
        sid = self.opened("pt-abc12345", b"one\n", ScoError("not_found", "no such job"))
        self.manager.read(sid)
        self.assertEqual(self.manager.read(sid)["state"], "error")
        self.round("pt-abc12345")
        got = self.manager.read(self.manager.open("pt-abc12345")["id"])
        self.assertEqual((got["state"], got["error"], got["lines"]), ("ended", None, ["one"]))

    def test_a_log_that_is_opened_again_too_late(self):
        """The panel still lists the run, but the platform hands nothing out any more."""
        self.manager.read(self.opened("pt-abc12345", b"one\n"))
        self.manager.close_all()
        sid = self.opened("pt-abc12345", ScoError("not_found", "no such job"))
        self.assertEqual(self.manager.read(sid)["state"], "error")
        self.round("pt-abc12345")
        self.assertEqual(self.manager.read(self.manager.open("pt-abc12345")["id"])["lines"], ["one"])

    def test_a_log_that_had_to_make_room_when_its_run_ended(self):
        first = self.opened("pt-abc12345", b"one\n")
        self.manager.read(first)
        self.clock.now += 1
        for name in ("pt-abc12346", "pt-abc12347"):
            self.manager.open(name)
        self.assertEqual(self.manager.read(first)["state"], "closed")
        self.round("pt-abc12345")
        self.assertEqual(self.manager.read(self.manager.open("pt-abc12345")["id"])["lines"], ["one"])

    def test_a_run_that_goes_on(self):
        """The tool has given up, not the run."""
        sid = self.opened("pt-abc12345", b"one\n", b"")
        self.manager.read(sid)
        self.assertEqual(self.manager.read(sid)["state"], "ended")
        self.assertNotEqual(self.manager.open("pt-abc12345")["state"], "ended")
        self.clock.now += logs.LATE
        self.round()
        self.assertEqual(self.manager._tails, {})

    def test_another_run_with_the_same_name(self):
        self.end("pt-abc12345", b"old\n")
        self.jobs = [job("pt-abc12345", uid="uid-2")]
        self.assertEqual(self.manager.open("pt-abc12345")["state"], "opening")
        self.manager.close_all()
        self.jobs[0]["phase"] = "queued"
        self.assertEqual(self.manager.read(self.manager.open("pt-abc12345")["id"])["lines"], ["old"])
        self.jobs[0]["phase"] = "running"
        self.end("pt-abc12345", b"new\n")
        self.assertEqual(self.manager.read(self.manager.open("pt-abc12345")["id"])["lines"], ["new"])
        self.assertEqual(len(self.manager._tails), 2)

    def test_a_run_that_waits_again(self):
        sid = self.opened("pt-abc12345", b"one\n")
        self.manager.read(sid)
        self.manager.close(sid)
        self.jobs[0]["phase"] = "queued"
        self.refused(404, "not_found", self.manager.open, "pt-abc12345")

    def test_twenty_at_most(self):
        names = ["pt-end%05d" % i for i in range(25)]
        self.jobs += [job(name) for name in names]
        for name in names:
            self.end(name, b"one\n")
        for name in names[:5]:
            self.refused(404, "not_found", self.manager.open, name)
        kept = [self.manager.open(name)["id"] for name in names[5:]]
        self.assertEqual(len(set(kept)), 20)
        # Logs that are opened and closed again do not take their place.
        self.jobs += [job("pt-more%04d" % i) for i in range(30)]
        for i in range(30):
            self.manager.read(self.opened("pt-more%04d" % i, b"one\n"))
        self.assertEqual([self.manager.open(name)["id"] for name in names[5:]], kept)
        self.assertLessEqual(len(self.manager._tails), 40)
        self.clock.now += logs.LATE
        self.round()
        self.assertEqual([t.id for t in self.manager._tails.values()], kept)

    def test_they_go_with_the_logs(self):
        """Switched off, or another account: nothing of them stays."""
        for change in ({"logs": {"enabled": False}}, {"workspace": "demo-ws-2"}, {"user_name": "L900000002"}):
            self.jobs = [job("pt-abc12345")]
            before = self.cfg.values
            self.end("pt-abc12345", b"one\n")
            self.assertEqual(self.manager.open("pt-abc12345")["state"], "ended")
            self.cfg.values = dict(before, **change)
            self.manager.sweep()
            self.assertEqual(self.manager._tails, {}, change)
            self.cfg.values = before
            self.refused(404, "not_found", self.manager.open, "pt-abc12345")

    def test_secrets_stay_masked(self):
        secret = SAMPLES["HEX40"].encode()
        said = b"password=" + secret + b"\ntoken " + secret
        with self.assertLogs("scpanel", logging.DEBUG) as caught:
            logging.getLogger("scpanel").debug("so that there is one")
            self.end("pt-abc12345", said)
            self.manager.read(self.opened("pt-abc12346", said[:-31]))  # closed in the middle of the second one
            self.manager.close_all()
            self.round("pt-abc12346")
            got = [self.manager.read(self.manager.open(name)["id"])["lines"] for name in ("pt-abc12345", "pt-abc12346")]
        self.assertEqual(got, [["password=" + MASK, "token " + MASK], ["password=" + MASK, "token "]])
        self.assertEqual(caught.output, ["DEBUG:scpanel:so that there is one"])


@unittest.skipIf(os.name == "nt", "needs /bin/sh")
class WholeWayTests(unittest.TestCase):
    """From a process in the place of sco to the lines."""

    def test_script(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "sco")
            with open(script, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nprintf 'start\\nWANDB_API_KEY=%s\\n'\n"
                        "printf ' 50%%%%\\r100%%%%\\r\\ndone\\n'\n" % SAMPLES["HEX40"])
            os.chmod(script, stat.S_IRWXU)
            manager = LogManager(Config(), Sco(path=script), lambda: [job("pt-abc12345")])
            self.addCleanup(manager.close_all)
            sid, lines, deadline = manager.open("pt-abc12345")["id"], [], time.monotonic() + 60
            while time.monotonic() < deadline:
                got = manager.read(sid, len(lines))
                lines += got["lines"]
                if got["state"] in logs.OVER:
                    break
                time.sleep(0.01)
            self.assertEqual((got["state"], got["error"]), ("ended", None))
            self.assertEqual(lines, ["start", "WANDB_API_KEY=" + MASK, "100%", "done"])
            self.assertEqual(os.listdir(d), ["sco"])

    def test_stream_of_sco_fits(self):
        """The fake above answers like the real thing."""
        real = LogStream(lambda on_text, stopped: on_text(b"x"))
        self.addCleanup(real.close)
        for name in ("read", "close"):
            self.assertTrue(callable(getattr(real, name)))
            self.assertTrue(callable(getattr(FakeStream(), name)))


if __name__ == "__main__":
    unittest.main()
