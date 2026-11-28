"""OpenAI SDK 客户端示例。

凭据全部从环境变量读取，禁止在源码中硬编码 Key。
"""

import os

import openai

api_key = os.getenv("ANYROUTER_API_KEY")
base_url = os.getenv("OPENAI_COMPAT_BASE_URL", "https://anyrouter.top/v1")
if not api_key:
    raise SystemExit("请先设置 ANYROUTER_API_KEY 环境变量")

client = openai.OpenAI(api_key=api_key, base_url=base_url)

messages = [{"content": "你好，你是谁啊", "role": "user"}]

# 通过 LiteLLM 代理调用
response = client.chat.completions.create(
    model="claude-haiku-4-5-20251001",  # 使用 config.yaml 中定义的模型名
    messages=messages,
    stream=True
)

for chunk in response:
    if chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
print()