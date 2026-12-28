# A-B-C 自动化工程工作流

A 汇总反馈并等待用户选择问题。B 仅处理已选择问题，将其拆成有明确文件、依赖和验收命令的小任务，并派发工程助手。C 执行测试、静态检查和验收，输出 PASS 或 FAIL。FAIL 回传 B 修复后重测，PASS 记录证据并通知 A。

状态机：`COLLECTING -> DIGEST_READY -> WAITING_USER_SELECTION -> SELECTED -> DECOMPOSED -> ASSIGNED -> IN_PROGRESS -> READY_FOR_TEST -> TESTING -> PASSED -> DONE`。失败路径为 `TESTING -> TEST_FAILED -> REWORK_REQUIRED -> ASSIGNED`。达到最大循环次数后升级给用户。

A 输出 `feedback_digest`，含 `issues[]`、证据、优先级和 `selected_issue_ids`。用户确认前后者必须为 null。

B 每个任务含 `task_id`、目标、文件范围、依赖、风险、`acceptance_tests`、负责人和状态。

C 失败报告含任务 ID、严重度、复现步骤、预期、实际、日志、证据、疑似区域、建议修复和回归范围。C 不扩大需求范围。

## 工程子代理执行器

运行 `python engineering_worker.py --once` 会自动领取一个 `assigned` 或 `needs_fix` 任务。执行器调用本机 Codex CLI，在任务文件限定的范围内修改代码，运行 `acceptance_tests`，收集 Git diff 和测试日志。

- 任务状态会更新为 `ready_for_test` 或 `test_failed`。
- 结果写入 `.abc_results/TASK-xxx.json`，B 可据此安排修复，C 可据此验收。
- 多个 worker 可并行启动，`.claimed` 锁文件防止同一任务被重复领取。
- 使用 `--task TASK-001` 可指定任务，使用 `--timeout` 可设置超时秒数。

## C 自动验收执行器

运行 `python acceptance_agent.py --task TASK-001`，C 会读取 `.abc_tasks/TASK-001.json` 和 `.abc_results/TASK-001.json`，逐项执行任务验收命令，再运行完整回归测试 `python -m unittest discover -s tests`。

- 通过时任务状态变为 `passed`，报告写入 `.abc_reports/TASK-001.json`。
- 失败时任务状态变为 `needs_fix`，报告包含复现命令、实际输出、疑似文件、建议修复和回归范围，B 可直接据此重新拆解任务。
- 不传 `--task` 时会验收所有处于 `ready_for_test` 或 `in_progress` 且已有工程结果的任务。
