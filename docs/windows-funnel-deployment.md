# Windows 本机 Docker 公网部署

Windows 电脑同时运行 Docker Desktop、本机模型和 Tailscale。Tailscale Funnel 提供固定的 `*.ts.net` HTTPS 地址，任何人都可以用浏览器打开首页、注册页和登录页。个人资料、简历和面试等功能需要登录项目账号。电脑关机、睡眠或断网时，网站及 AI 会暂停服务。

## 1. 准备电脑

安装并启动 Docker Desktop 的 Linux 容器引擎。如果使用 WSL 2 且提示缺少 WSL，在管理员 PowerShell 执行 `wsl --install --no-distribution`，按 Windows 提示重启。Windows 已启用 Windows Hypervisor Platform 和 Virtual Machine Platform 时，也可以在 Docker Desktop 的 General 设置中选择 Docker VMM。若路径挂载报未共享，在 Docker Desktop 的 File sharing 设置中添加对应目录。用 `docker info` 确认引擎可用，安装并登录 Tailscale。保持电脑接电、联网并登录运行模型的 Windows 用户。 [Docker 安装说明](https://docs.docker.com/desktop/setup/install/windows-install/) · [Docker VMM 说明](https://docs.docker.com/desktop/features/vmm/) · [Tailscale 安装说明](https://tailscale.com/docs/install/windows)

在仓库根目录用 PowerShell 7 执行。下文使用一个函数固定 Compose 项目名，避免与其他部署共用数据卷。如果尚未配置 `.env.docker.windows`，把 `SESSION_SECRET` 填为独立生成的随机密钥。保留两个 `host.docker.internal` 模型端点，并核对 `LLM_MODEL` 与本机 `.env` 一致。

```powershell
if (-not (Test-Path -LiteralPath .env.docker.windows)) {
    Copy-Item .env.docker.windows.example .env.docker.windows
    .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
}
function Invoke-CareerDocker {
    docker compose --project-name career-local --env-file .env.docker.windows -f compose.yaml -f compose.windows.yaml @args
}
Invoke-CareerDocker config --quiet
Invoke-CareerDocker build app
```

按照 [本机免费模型配置](../README.md#windows-本机免费模型) 准备 Ollama 和 Windows 语音依赖。启动脚本通过 `Career Platform Models` 计划任务按需启动模型，端口为 `127.0.0.1:11434` 和 `127.0.0.1:8766`。

## 2. 首次导入现有数据

停掉正在使用原始 `data/app.db` 的网站进程，保留模型服务。以下命令创建含数据库、音频和导出文件的快照，再将快照只读挂载到一次性容器，导入空的数据卷。此后 SQLite 运行在 Docker 的 Linux 数据卷，原本机库作为迁移前备份。重复上线时保留已有数据卷。

```powershell
$taskSnapshotRoot = Join-Path $env:LOCALAPPDATA 'CareerPlatform\Snapshots'
New-Item -ItemType Directory -Path $taskSnapshotRoot -Force | Out-Null
$taskSnapshot = Join-Path $taskSnapshotRoot ([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ'))
.\.venv\Scripts\python.exe -B -m scripts.backup_deployment .\data $taskSnapshot
if ($LASTEXITCODE -ne 0) { throw '无法创建本机快照' }
Invoke-CareerDocker run --rm --no-deps --user 0:0 -v "${taskSnapshot}:/snapshot:ro" app sh -ec 'test -f /snapshot/.complete && test -s /snapshot/app.db && test -z "$(ls -A /data)" && cp -a /snapshot/. /data/ && chown -R 10001:10001 /data && chmod -R u=rwX,go= /data'
if ($LASTEXITCODE -ne 0) { throw '导入失败或目标数据卷已有数据' }
foreach ($taskMigration in @('p3','p4','p5')) {
    Invoke-CareerDocker run --rm --no-deps app python -m "scripts.migrate_$taskMigration"
    if ($LASTEXITCODE -ne 0) { throw "迁移失败 $taskMigration" }
}
```

启用公网入口前，重置任何仍在使用公开默认密码的演示账号，步骤见 [公网部署手册的数据迁移小节](docker-deployment.md#3-迁移现有账号和文件)。若重用已准备的快照，先确认原服务停机后没有再写入业务数据，否则重新备份。快照和运行数据都留在本机。

## 3. 一键启动并开放 HTTPS 访问

完成首次配置和数据导入后，在资源管理器双击 [start-career-platform.cmd](../start-career-platform.cmd)。脚本启动 Docker Desktop、Ollama、语音服务、网站容器和反向代理，检查容器能访问本机模型，再启用或沿用 Tailscale Funnel。启动成功后窗口会显示 HTTPS 地址。

网站容器和模型按需启动。Windows 重启后，登录并双击脚本以恢复服务。重复双击时，脚本会检测已运行的服务。首次启用 Funnel 时，按启动窗口提示完成浏览器授权。 [Tailscale Funnel 文档](https://tailscale.com/docs/reference/tailscale-cli/funnel)

用手机流量确认首页、注册页和登录页可以直接打开，未登录时打开个人资料会跳到登录页，登录后可录音，再分享网址。

暂停外部访问时运行 `tailscale funnel --https=443 off`。部署更新前先安排备份，保留 Compose 的数据卷。
