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

完成首次配置和数据导入后，在资源管理器双击 [start-career-platform.cmd](../start-career-platform.cmd)。脚本启动 Docker Desktop、Ollama、语音服务、网站容器和反向代理，检查容器能访问本机模型，再启动 Tailscale 托盘并启用或沿用 Funnel。

看到 `Public HTTPS verified via` 和 `Website ready` 后可分享显示的 HTTPS 地址。按回车关闭启动窗口，后台监控继续运行。电脑浏览器如果受系统代理影响，可在启动窗口输入 **B** 并回车，用单独的 Edge 窗口直连网站。该窗口使用独立配置目录，需重新登录，窗口内的请求不经过代理。脚本不改 Windows 系统代理和 Clash。

启动器向阿里公共 DNS 查询公开域名的 IPv4 地址，必要时换用腾讯 DNSPod。它跳过本机、私网和 Tailscale 内网地址，最多尝试四个不同的公网地址。curl 直连时仍按原域名验证 HTTPS 证书。至少一个公网入口的 `/healthz` 返回 HTTP 200 且应用和数据库状态均为 `ok`，才会报告成功。两家公共 DNS 均不可用时会报告无法验证。检测覆盖本机到公网入口的链路，各地运营商及客户端代理仍可能影响访问。

网站容器和模型按需启动。Windows 重启后，登录并双击脚本以恢复服务。重复双击时，脚本会检测已运行的服务。首次启用 Funnel 时，按启动窗口提示完成浏览器授权。 [Tailscale Funnel 文档](https://tailscale.com/docs/reference/tailscale-cli/funnel)

用手机流量确认首页、注册页和登录页可以直接打开，未登录时打开个人资料会跳到登录页，登录后可录音，再分享网址。

## 4. 自动恢复与暂停

后台监控随启动器启动，同一 Windows 会话只运行一个。约 30 秒后进行首次检查，正常时每次检查结束后等待 60 秒。检查失败后从 15 秒起逐步延长等待，最长 120 秒。监控会重新打开退出的 Tailscale 托盘、尝试连接离线节点、恢复缺失的 Funnel 映射，并再次检查公网。连续失败三次后，下轮会额外尝试一次 `tailscale up`。已有启动记录时，启动期间离线也会按上次域名重试。

监控锁定启动时的域名，只恢复指向项目 `127.0.0.1:8080` 的 HTTPS 入口。登录失效、需要人工授权、其他路由占用 443 时，请按提示处理后重新双击。网站或模型被手动关闭时也需要重新双击。监控不会自行安装服务或设置开机启动。

在仓库根目录的 PowerShell 中查看日志或停止监控。停止监控后网站仍可访问。

```powershell
Get-Content "$env:LOCALAPPDATA\CareerPlatform\funnel.log" -Tail 15
.\start-career-platform.cmd stop
```

**暂停外部访问前先停止监控**，否则入口可能被自动恢复。确认看到 `Monitor stopped` 后，用本机 Tailscale CLI 执行 `tailscale funnel --https=443 off`。如果命令不在 PATH 中，可在 PowerShell 运行以下命令定位已安装的 CLI。

```powershell
$service = Get-CimInstance Win32_Service -Filter "Name = 'Tailscale'"
if ($service.PathName -match '^"?(.+?\.exe)') {
    & (Join-Path (Split-Path -Parent $Matches[1]) 'tailscale.exe') funnel --https=443 off
}
```

部署更新前先安排备份，保留 Compose 的数据卷。更新监控脚本时，先停止监控再重新双击以加载新版本。
