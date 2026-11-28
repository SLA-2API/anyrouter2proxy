"""Anthropic SDK 客户端示例。

凭据全部从环境变量读取，禁止在源码中硬编码 Key。
调用链路：本脚本 → 本地代理（默认 http://127.0.0.1:8088）。

环境变量：
  ANTHROPIC_AUTH_TOKEN   本地代理要求的鉴权 Key（必填）
  ANTHROPIC_BASE_URL     本地代理地址（默认 http://127.0.0.1:8088）
  ANTHROPIC_MODEL        模型名（默认 claude-haiku-4-5-20251001）
"""

import os

import anthropic

api_key = os.getenv("ANTHROPIC_AUTH_TOKEN")
if not api_key:
    raise SystemExit("请先设置 ANTHROPIC_AUTH_TOKEN 环境变量")

client = anthropic.Anthropic(
    api_key=api_key,
    base_url=os.getenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8088"),
)

messages = [{"role": "user", "content": "你好，你是谁啊"}]

print("正在通过本地代理调用...")

try:
    print("响应内容：\n" + "=" * 50)

    with client.messages.stream(
        model=os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
        max_tokens=int(os.getenv("DEFAULT_MAX_TOKENS", "1024")),
        messages=messages,
        temperature=0.7,
    ) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)

    print("\n" + "=" * 50)
    print("\n调用成功!")

except anthropic.APIConnectionError as exc:
    print(f"\n连接错误: {exc}")
    print("\n请确认本地代理已启动，且 ANTHROPIC_BASE_URL 配置正确。")
except anthropic.APIStatusError as exc:
    print(f"\nAPI 错误: {exc.status_code}")
    print(f"错误信息: {exc.message}")
except Exception as exc:  # noqa: BLE001 - 示例脚本需要打印所有异常
    print(f"\n意外错误: {exc}")
