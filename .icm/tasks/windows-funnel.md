---
id: windows-funnel
owner: Codex
baseline: 22dbbd8
phase: "05"
status: done
---

# Windows 公网检查与掉线恢复

## 接手

在 p1-foundation 上修改双击入口，保留原有 25 个无关未跟踪文件。用户要求不改变系统代理。

## 需求

网站本机正常时曾出现 Tailscale NoState、托盘退出和手机无法访问。恢复后同一域名在本机解析为 100 网段，无法证明公网可达。启动成功需经公网 HTTPS 验证。窗口关闭后仍监控，重复启动不叠加，允许主动停止。

## 设计

保留模型与 Docker 启动顺序。先测公共 DNS、直连 HTTPS 和隧道状态分支，再接入启动器与同会话后台监控，最后核对公网和重复启动。绑定已确认的域名和本项目回环端口，遇到其他站点不改配置。回退前先停止监控，恢复启动文件即可，无数据迁移。

## 开发

[双击入口](../../start-career-platform.cmd)保留原有模型与容器流程。[启动器](../../scripts/start_windows_deployment.ps1)调用[隧道与监控逻辑](../../scripts/windows_funnel.ps1)，[公网探测](../../scripts/public_health.py)使用公共 DNS 和指定 IP 的 HTTPS 请求。可选独立 Edge 窗口直连。没有变更系统代理、Clash、业务接口或数据库结构。

## 验证

- Windows PowerShell 5.1、Python 3.13.9。旧逻辑在模拟仅内网可达时仍打印成功，新版拒绝仅返回内网 IP 的 DNS 结果。
- `.\.venv\Scripts\python.exe -B -m pytest -ra` 通过 435 项，1857 条弃用警告。最终复测 `tests/test_windows_funnel.py` 通过 6 项，覆盖 DNS 回退、多个公网入口、健康响应校验及 PowerShell 场景。隔离测试覆盖离线、丢失映射、其他服务占用、重试、授权超时。
- 执行 `.\start-career-platform.cmd stop` 后连续两次运行 `.\start-career-platform.cmd`，均退出 0，复用同一个监控 PID，启动窗口退出后日志记录后台 HTTPS 成功。Edge 桌面及模拟手机通过公网 IP 访问首页、注册和登录页均为 200，未登录访问个人资料跳转登录。
- 排查时用户已确认手机流量打开首页。改动后未再次操作实体手机，也未主动中断真实公网服务。只验证本机到公网入口，无法覆盖所有客户端代理和运营商。

## 交付

已按[Windows 手册](../../docs/windows-funnel-deployment.md)在当前会话启动。停止监控不关闭 Funnel。手动停服前应先停止监控。独立 Edge 配置不继承常用浏览器的登录状态。

## 阶段放行

01、02 根据用户请求和实际复现确认。03 完成脚本和回归测试，04 完成上述验证，05 已恢复原有公网入口并启动单实例监控。
