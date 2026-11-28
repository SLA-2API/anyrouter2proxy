# 安全说明与凭据事件响应

本文件记录原项目历史中的凭据泄露、处置方式和后续防护约定。

> 本仓库（SLA-2API/anyrouter2proxy）是由原仓库当前工作区独立重建的版本，**不包含原仓库的 Git 历史**；下表中的原仓库提交号仅用于追溯，相关对象不在本仓库中。

## 一、已发现的历史泄露

> 说明：以下只列出位置与提交，不在仓库中重复保存真实 Key。

| 类型 | 位置 | 原仓库引入提交 | 当前状态 |
|------|------|----------|----------|
| AnyRouter API Key | `packetcapture/anyrouter2anthropicclaudecodenodejs.txt` | `d8a363b` | 工作区已脱敏为 `sk-REDACTED-BY-SECURITY-AUDIT`，**Git 历史仍包含** |
| AnyRouter API Key | `conf_anthropic20251212.yaml`、`openai_client.py`、`anthropic2openai_proxy.py` | `9318aee`、`dbd7e6c` | 已改为环境变量 / `os.environ` 引用，**历史仍包含** |
| AnyRouter API Key | `README.md` 部署示例 | `710bae0`、`dbd7e6c` | 已改为占位符，**历史仍包含** |
| 公共体验 Key | `README.md` | `00042f4`、`b980e76`、`77c907c` | 已移除，**历史仍包含** |
| 管理端密码 | `docker-compose.yml` 的 `ADMIN_PASSWORD` 默认值 | `732c7a2` | 已移除默认值，改为首次启动自动生成，**历史仍包含** |

原仓库历史中曾包含真实凭据，本仓库已用全新历史重建，因此不会再次分发这些对象。但只要原仓库曾经公开，相关 Key 仍应按“已泄露”处理。

## 二、立即处置清单

1. **吊销并轮换**所有在历史中出现过的 AnyRouter / 中转站 Key。
2. 修改所有使用过 `change-this-password`、`changeme` 或 compose 中旧默认值的管理端密码。
3. 检查这些 Key 的账单、调用记录和异常额度消耗。
4. 清理 Git 历史（见下一节），然后强制推送并通知所有协作者重新克隆。
5. 如果仓库曾公开，给相关 Key 设置更低的额度上限并开启调用告警。

## 三、清理 Git 历史

推荐使用 [`git filter-repo`](https://github.com/newren/git-filter-repo)：

```bash
# 1. 备份仓库（非常重要）
git clone --mirror <repo-url> repo-backup.git

# 2. 在仓库外创建替换表（不要提交到 Git）。
#    把安全审计/私密渠道中记录的泄露值按“旧值==>新值”逐行填入：
cat > /tmp/secret-replacements.txt <<'EOF'
<泄露的 Key 1>==>sk-REDACTED
<泄露的 Key 2>==>sk-REDACTED
<compose 旧管理员密码>==>REDACTED
EOF

# 3. 执行历史替换
git filter-repo --force --replace-text /tmp/secret-replacements.txt

# 4. 检查结果（历史中不应再出现真实 Key）
git log --all -p --pretty=format: | grep -aE 'sk-[A-Za-z0-9]{20,}' | sort -u

# 5. 强制推送（会改写提交 ID，提前通知协作者）
git push --force --all
git push --force --tags
```

也可以使用 BFG Repo-Cleaner：

```bash
bfg --replace-text replacements.txt
git reflog expire --expire=now --all
git gc --prune=now --aggressive
git push --force
```

> 历史改写后，所有协作者必须重新 `git clone`；旧的本地分支不要再推送，否则会把泄露内容带回远端。

## 四、防止再次发生

- 提交前运行密钥扫描：`gitleaks detect --source . --verbose` 或 `trufflehog filesystem .`。
- 抓包文件只提交脱敏版本；`packetcapture/*.pcap` 与 `*.new.txt` 默认被 `.gitignore` 忽略。
- 示例代码统一从环境变量读取凭据，禁止硬编码；本仓库的 `*_client.py` 与 LiteLLM 配置已改为环境变量。
- 管理端不设置固定默认密码：`ADMIN_PASSWORD` 留空时由程序生成并写入 `.env`。
- 配置 `ANYROUTER_API_KEY` 时必须同时配置 `PROXY_API_KEY`，否则代理会拒绝匿名访问。
- 建议在 CI 中增加 secret scanning；一旦命中立即阻断合并。
