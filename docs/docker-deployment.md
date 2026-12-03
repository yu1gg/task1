# Docker 公网部署

香港 Ubuntu 24.04 云服务器运行 FastAPI、SQLite 和 Caddy。首批邀请试用从 2 核、4 GB 内存起步。网站在云端持续运行，AI 依赖当前 Windows 电脑在线。应用一次只运行一个容器和一个 Uvicorn worker。

## 1. 连接 Windows 模型

在 Windows 完成 [本机免费模型配置](../README.md#windows-本机免费模型)，确保 `.env` 的模型地址仍是 `127.0.0.1`，并确认当前 Windows 用户有 `Microsoft Huihui Desktop` 音色。先在 PowerShell 手动启动并检查两个端口。

```powershell
.\.venv\Scripts\python.exe -B -m scripts.start_local_ai --models-only
```

```powershell
curl.exe --fail --noproxy '*' http://127.0.0.1:11434/api/tags
curl.exe --fail --noproxy '*' http://127.0.0.1:8766/healthz
Get-NetTCPConnection -LocalPort 11434,8766 -State Listen | Select-Object LocalAddress,LocalPort
```

确认监听地址是 `127.0.0.1`。如果已运行的 Ollama 监听公网或局域网地址，先停止该实例，再由启动器以回环配置启动。

用同一个 Tailscale 网络连接香港服务器和 Windows。给云主机和 Windows 分别分配 `tag:career-web` 和 `tag:career-models`，把这条 grant 加入现有策略的 `grants`，并在 `tagOwners` 中将两个 tag 授权给管理员。检查全网通行等宽泛规则，确保其他设备无法访问 Windows 模型端口。

```json
{
  "src": ["tag:career-web"],
  "dst": ["tag:career-models"],
  "ip": ["tcp:11434", "tcp:8766"]
}
```

在管理员 PowerShell 中仅向私网转发两个回环端口，并记录 Windows Tailscale IPv4 地址。

```powershell
tailscale serve --bg --tcp=11434 tcp://127.0.0.1:11434
tailscale serve --bg --tcp=8766 tcp://127.0.0.1:8766
tailscale serve status
tailscale ip -4
```

在验证手动启动后，先按 `Ctrl+C` 结束它。用当前 Windows 用户配置登录时启动的计划任务。电脑接电时保持唤醒，重启后登录同一用户并复查两个端点。登录任务配置了失败重启，模型启动器也会按现有逻辑探测并重启自己启动的服务。

```powershell
$taskRepo = (Get-Location).Path
$taskUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskAction = New-ScheduledTaskAction -Execute (Join-Path $taskRepo '.venv\Scripts\python.exe') -Argument '-B -m scripts.start_local_ai --models-only' -WorkingDirectory $taskRepo
$taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $taskUser
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $taskUser -LogonType Interactive -RunLevel Limited
$taskSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'Career Platform Models' -Action $taskAction -Trigger $taskTrigger -Settings $taskSettings -Principal $taskPrincipal
Start-ScheduledTask -TaskName 'Career Platform Models'
```

## 2. 配置云服务器和邀请凭证

使用 SSH 密钥配置香港云主机并安装 Docker Engine 和 Compose 插件。把当前版本的项目代码放到服务器。配置域名 A 记录到公网 IPv4，仅在有可用 IPv6 时添加 AAAA 记录。安全组开放 TCP 80 和 443，SSH 限管理来源。正式迁移完成前保持安全组的 Web 端口关闭。 [Docker 官方安装文档](https://docs.docker.com/engine/install/ubuntu/)

以下命令在服务器的项目根目录运行。用 `nano .env.docker` 填写正式域名、私下生成的会话密钥和模型地址。模型地址分别为 `http://<Windows Tailscale IPv4>:11434/v1` 和 `http://<Windows Tailscale IPv4>:8766/v1`。`LLM_MODEL` 与 Windows `.env` 一致。`TEACHER_INVITE_CODE` 留空时关闭应用内教师注册，已有教师账号可照常登录。

```bash
umask 077
cp -n .env.docker.example .env.docker
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
mkdir -m 700 -p deploy-secrets
touch deploy-secrets/invite-users.caddy
sudo install -d -m 700 -o 10001 -g 10001 deploy-data
docker compose --env-file .env.docker config --quiet
docker compose --env-file .env.docker build app
```

为每位受邀者单独生成一段随机密码，私下交给本人。运行下方命令并在交互提示中输入该密码，将输出的哈希写入 `deploy-secrets/invite-users.caddy`，一行一个 `用户名 哈希`。用编辑器写入以保留哈希里的 `$` 字符。该文件留在服务器，应用内账号继续通过网页登录。

```bash
docker compose --env-file .env.docker run --rm --no-deps caddy caddy hash-password
```

上线后增删凭证时，先执行 `docker compose --env-file .env.docker exec caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile`，通过后执行 `docker compose --env-file .env.docker exec caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile --force`。`--force` 会在只有导入的凭证文件变化时重载配置。 [Caddy CLI 文档](https://caddyserver.com/docs/command-line#caddy-reload)

## 3. 迁移现有账号和文件

先确认迁移授权和源库路径。停止本地网站和所有写入任务。模型可以继续通过 `--models-only` 运行。以下 PowerShell 命令为默认的 `data/app.db` 创建一致备份，再传输到服务器的新建私有目录。先把示例 SSH 目标替换为自己的服务器账号和地址，并将本地临时目录放在受保护的磁盘上。

```powershell
$taskRelease = 'career-bootstrap-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$taskServer = 'deploy@your-server'
$taskSnapshot = Join-Path ([IO.Path]::GetTempPath()) $taskRelease
.\.venv\Scripts\python.exe -B -m scripts.backup_deployment .\data $taskSnapshot
if ($LASTEXITCODE -ne 0) { throw '备份失败' }
$taskArchive = "$taskSnapshot.tar.gz"
tar.exe -czf $taskArchive -C $taskSnapshot .
if ($LASTEXITCODE -ne 0) { throw '压缩失败' }
ssh.exe $taskServer "umask 077 && mkdir -m 700 $taskRelease"
if ($LASTEXITCODE -ne 0) { throw '服务器备份目录创建失败' }
scp.exe $taskArchive "${taskServer}:${taskRelease}/data.tar.gz"
if ($LASTEXITCODE -ne 0) { throw '传输失败' }
$taskRelease
```

在从未启动应用的正式服务器上，将 `bootstrap` 中的目录名换成上一段输出的名称。下方命令要求 `deploy-data` 为空，会把归档解到新建的私有目录。保留原归档和原本机库，完成数据复制和迁移后才启动服务。

```bash
umask 077
bootstrap="$HOME/career-bootstrap-20261202T012345Z/data.tar.gz"
chmod 600 "$bootstrap" || exit 1
stage=$(mktemp -d) || exit 1
tar -xzf "$bootstrap" -C "$stage" || exit 1
test -f "$stage/.complete" && test -s "$stage/app.db" || exit 1
existing=$(sudo find deploy-data -mindepth 1 -print -quit) || exit 1
test -z "$existing" || exit 1
sudo cp -a "$stage/." deploy-data/ || exit 1
sudo chown -hR 10001:10001 deploy-data || exit 1
for stage_name in p3 p4 p5; do
  docker compose --env-file .env.docker run --rm --no-deps app python -m "scripts.migrate_$stage_name" || exit 1
done
docker compose --env-file .env.docker run --rm --no-deps app python -c 'import sqlite3; db = sqlite3.connect("file:/data/app.db?mode=ro", uri=True); assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]; print("SQLite quick_check: ok")'
```

如果副本中保留了使用默认密码的演示账号，在上线前分别重置。将命令末尾的 `demo_username` 换成对应用户名。新密码从终端安全输入，设置为至少 12 位且不超过 72 UTF-8 字节。公网站点的会话密钥与本机不同，已有账号首次访问需要重新登录。

```bash
docker compose --env-file .env.docker run --rm --no-deps app python -c '
from getpass import getpass
import sys
from sqlalchemy import select
from app.auth import hash_password
from app.db import SessionLocal
from app.models import User

password = getpass("New password: ")
if len(password) < 12 or len(password.encode()) > 72:
    sys.exit("Invalid password length")
with SessionLocal.begin() as db:
    user = db.scalar(select(User).where(User.username == sys.argv[1]))
    if user is None:
        sys.exit("Account not found")
    user.password_hash = hash_password(password)
' demo_username
```

## 4. 启动和验收

先启动应用，从容器内确认网站和两个私有模型端点可达。然后开放云安全组的 Web 端口并启动 Caddy。

```bash
docker compose --env-file .env.docker up -d --wait app &&
docker compose --env-file .env.docker exec -T app python -c 'from urllib.request import urlopen; from app.config import settings; urls = ("http://127.0.0.1:8000/healthz", settings.deepseek_base_url.removesuffix("/v1") + "/api/tags", settings.speech_base_url.removesuffix("/v1") + "/healthz"); print([urlopen(url, timeout=5).status for url in urls])' || exit 1
```

三个端点均返回 `200` 后，开放云安全组的 Web 端口，再执行下方命令。

```bash
docker compose --env-file .env.docker up -d --wait
docker compose --env-file .env.docker logs --tail=50 app caddy
```

用手机流量确认 HTTP 跳转到 HTTPS、证书有效、未提供邀请凭证时收到 `401`，受邀后能登录。用迁移账号检查已有记录，生成一份 AI 简历，实际录音并完成语音面试，再用教师账号验证一次导出。确认公网无法连接 8000、11434、8766 端口。断开 Windows 模型服务后验证网页和登录仍可用，再重启模型并重试 AI 操作。

若先做隔离检查，把 `.env.docker` 的副本命名为 `.env.docker.smoke`，将 `SITE_DOMAIN` 设为 `localhost`。把 `APP_DATA_PATH` 和 `INVITE_CREDENTIALS_DIR` 指向空的独立目录，数据目录同样用 `sudo install -d -m 700 -o 10001 -g 10001` 创建。限制 Web 端口只对测试来源开放。此时命令使用 `docker compose -p career-smoke --env-file .env.docker.smoke`。创建测试凭证后用 `curl -k https://localhost/healthz` 确认 `401`，用 `curl -k -u 测试用户名 https://localhost/healthz` 在提示中输入密码，确认 `200`。注册测试账号，执行 `up -d --wait --force-recreate app`，再验证能继续登录。`-k` 仅用于本机 Caddy 测试证书。隔离验证结束后，对测试项目执行 `down` 释放端口，再启动正式站点。

## 5. 备份和恢复

选用低峰期，成套备份 SQLite、语音和导出文件。备份存到项目目录之外并限制读取权限，另存一份加密的异机副本。执行下列命令前确认 `deploy-data` 对应当前线上目录。

```bash
sudo install -d -m 700 /var/backups/career-platform
snapshot="/var/backups/career-platform/$(date -u +%Y%m%dT%H%M%SZ)"
docker compose --env-file .env.docker stop app || exit 1
backup_status=0
sudo python3 -m scripts.backup_deployment deploy-data "$snapshot" || backup_status=$?
docker compose --env-file .env.docker up -d --wait app || exit 1
test "$backup_status" -eq 0 || exit "$backup_status"
```

恢复时先把同一份备份复制到新目录。以下命令使用上一段生成的 `snapshot`，保留当前数据目录，同时暂停公网入口。

```bash
test -n "$snapshot" && sudo test -f "$snapshot/.complete" && sudo test -s "$snapshot/app.db" || exit 1
restored=$(mktemp -d "$HOME/career-restored.XXXXXX") || exit 1
sudo cp -a "$snapshot/." "$restored/" || exit 1
sudo chown -hR 10001:10001 "$restored" || exit 1
docker compose --env-file .env.docker stop caddy app || exit 1
APP_DATA_PATH="$restored" docker compose --env-file .env.docker up -d --wait app
```

通过容器内 `/healthz` 和受控的账号及文件检查后，将 `.env.docker` 中 `APP_DATA_PATH` 写为 `$restored` 对应的绝对路径，再执行 `docker compose --env-file .env.docker up -d --wait` 恢复公网入口。验证失败时用原 `.env.docker` 重新启动即可切回。后续备份使用生效的路径。若需要回退应用版本，先验证上个版本能读取最新线上备份，避免用首次迁移的旧快照覆盖上线后产生的数据。
