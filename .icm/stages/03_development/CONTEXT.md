# 03 功能开发

## 输入

- 本次工作读取 [任务卡](../../tasks/) 中已放行的设计、Git 基线和计划改动范围。
- 参考 [仓库指南](../../../AGENTS.md) 和目标目录适用的规范。按设计读取指定实现、调用方及邻近测试。

## 工作与输出

核对现有差异，按获准范围实施，优先复用当前逻辑。按仓库测试规范处理回归。把实际差异、实现偏差和最小相关检查写入任务卡「开发」。

例如教师批量简历导出任务，可从 [导出路由](../../../app/routers/resume_export.py) 追到 [任务编号分配](../../../app/services/resume_export_queue.py) 和 [消费者](../../../app/services/resume_export_worker.py)。涉及联系方式时再读取 [资料路由](../../../app/routers/profile.py) 与 [导出许可逻辑](../../../app/services/resume_exports.py)。对应 [路由测试](../../../tests/test_resume_export_routes.py) 和 [消费者测试](../../../tests/test_resume_export_worker.py) 提供最小回归入口。

## 放行

核对实际差异符合批准范围，最小相关检查已通过或纯文档任务已明确安排相应静态检查。范围调整按原规范确认，待修复的失败留在任务卡。
