# 有限域实验参数优化 1.0

在包根运行以下命令。Python 3.9+，不需联网或安装依赖。

~~~sh
python3 -B examples/run_minimal_demo.py
python3 -B scripts/self_check.py --stdlib-only
~~~

正式使用由 Agent 或分析者阅读原件后按 SKILL.md 填两份 JSON。
示例只解释接口。真实任务从输入重建参数、约束、风险、证据与映射。
脚本使用标准库。可选本机 NumPy 交叉核验只写 crosscheck.json 与日志。
PDF 优先尝试本机 fitz、pdftotext、pypdf、pdfminer、pdfplumber，最后使用内置读取器。
盘点和搜索加 --stdlib-only 可关闭可选后端。

## 运行

~~~sh
S=/skills/weekly-skill
D=$S/scripts
I=/input
W=/app/work
O=/app/output
C=$I/case.json
python3 -B "$D/experiment_context_inventory.py" --work "$W" --input "$I" --case "$C" --output "$O"
python3 -B "$D/inspect_experiment_inputs.py" --work "$W" --constraints
# 按 schemas/optimization_plan.schema.json 写计划
python3 -B "$D/constraint_and_space_auditor.py" --work "$W" --spec "$W/optimization_plan.json"
python3 -B "$D/optimization_search_and_planner.py" --work "$W" --output "$O"
python3 -B "$D/optimization_search_and_planner.py" --work "$W" --rollback-verify
# 按 schemas/tradeoff_risk_payload.schema.json 写权衡和风险
python3 -B "$D/tradeoff_and_risk_reconciler.py" --work "$W" --payload "$W/tradeoff_risk_payload.json"
python3 -B "$D/contract_compiler.py" --case "$C" --work "$W" --output "$O" --append-missing-claims
python3 -B "$D/consistency_auditor.py" --case "$C" --work "$W" --output "$O"
~~~

三个目录必须独立。失败先看错误与 gate_report.json。从变更的步骤重新运行下游。
输出 result.json 遵循原契约，report.md 解释证据，candidate_parameters.csv 按参数分行，同一 run_id 费用只计一次。
constraint_and_risk_audit.csv 列规则和复核动作，tool_trace.json 保留命令与哈希，final_reply_brief.md 供短回复。
另有 Pareto 矩阵、SVG、清洗表和独立脚本。以 python3 -B repro_optimization.py 重建 optimization_results.json 到标准输出。
复跑脚本嵌入本案数据，应按原件权限管理，不公开分享。
手工修改脚本或输出后门禁会拒绝签发。仅对自己生成的可信工作区运行复核。

## 使用条件

同一参数空间、单位和响应口径才可合并。只支持数值网格、线性资源模型与按次槽位。
版本互斥。代理误差仅为经验估计，未包含批间漂移和仪器系统误差。
先做校准和对照，复核新观测后更新试点表与剩余预算。脚本不控制设备或发起采购。
无解保留缺口与 partial。权限、缺页或契约无法核实时，列出限制并人工复查。
规则维护在 config 的两个 JSON 兼容 YAML 文件，方法说明见 resources。更改单位表、证据或模型后重新盘点并自检。
代码和自编合成材料按 MIT 许可使用。
