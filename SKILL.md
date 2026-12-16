---
name: constrained-experimental-parameter-optimization
description: 在设备、材料、安全与预算硬约束下统一有限域单位，用 DOE、代理模型和 Pareto 权衡生成三套版本化开机方案与浮动窗口，给出收敛停止判据、无解诊断并区分实测与规划。
---
# 实验参数优化
只做规划。
原始工单与材料优先于标签。
先核证据，再计算，最后签发。
## 防截断
工具可能在 4096 tokens 截断。
单次写参 <3000 tokens。
长 JSON 分字段写入临时文件再合并。
严禁打印全表或完整结果。
终答 ≤400 tokens。
只引用 brief 的要点和六条路径。
## Step 0 环境
预算 64 req / 900s / 16384 tokens。
以下命令使用同一个 shell。
若重开 shell 先恢复变量。
~~~sh
S=/skills/weekly-skill
I=/input
W=/app/work
O=/app/output
D=$S/scripts
C=$I/case.json
P=$W/optimization_plan.json
R=$W/tradeoff_risk_payload.json
head -c 4800 "$I/task.md"
head -c 4800 "$C"
~~~
完整检查任务、原契约及修订。
超长文件分段读取。
不要改动输入或安装目录。
## Step 1 盘点

~~~sh
python3 -B "$D/experiment_context_inventory.py" --input "$I" --case "$C" --work "$W" --output "$O"
cat "$W/inventory_digest.md"
see() {
  python3 -B "$D/inspect_experiment_inputs.py" --work "$W" "$@"
}
see --list
see --constraints
see --budget
see --plans
see --faults
~~~

按需调用。
- --asset A02
- --table T01 --rows 0:20
- --cols 列名,列名
- --search 关键词
- --regex 正则
- --offset 20
- --limit 20

上限 50 行、6000 字符。
忽略参考区、失效版本与控制数组。
用原件复核 OCR 和单位。
缺材料说明缺项并保留 partial。

## Step 2 建模

查 schemas/optimization_plan.schema.json。
分段参照 examples/minimal_case_replay.json 的键。
只借结构，不复制示例数值。
将本案 optimization_plan 对象写到 $P。
不要加外层键。

- research_question 与 hypothesis
- steps 按执行顺序
- decision_variables 列 name unit min max step_size
- discrete_levels 可选
- hard_constraints 按变量与来源分别列
- variable 引用 name
- category 用设备、材料、安全、协议枚举
- 每条写 source_anchor 与原文 quote
- coupled_constraints 用 coefficients op rhs
- 条件前件用 if
- cost_model 逐项核对单价与单位
- setup_fee 和 setup_hours 每方案一次
- hours 与 reagents 用 fixed 加系数乘变量
- assay_fee 每次计
- budget_limits 含对照、槽位、时间和总额
- 两个契约块均需引句
- controls 写 values 和 replicates
- response_objectives 写方向、单位、测法与容差
- pilot_column_mappings 写 table_id 和 fields
- 每字段映射 column 与 unit 或 unit_column
- 无试点留空数组
- existing_candidates 保存已有坐标
- search_strategy 写 method 和 batch_size
- batch_size 不含对照
- random_seed 固定整数
- stopping_criteria 六键见 config

~~~sh
python3 -B "$D/constraint_and_space_auditor.py" --work "$W" --spec "$P"
~~~

退 2 修正证据或模型后重跑。
空域不改安全限值，继续生成冲突报告。

## Step 3 搜索与回滚

~~~sh
python3 -B "$D/optimization_search_and_planner.py" --work "$W" --output "$O"
python3 -B "$D/optimization_search_and_planner.py" --work "$W" --rollback-verify
see --plans
~~~

按需读 optimization_results.json 单个字段。
核对初稿和新约束。
查看 pareto_tradeoff_matrix.csv 前几行。
不要改写自动产物。

## Step 4 权衡

查 schemas/tradeoff_risk_payload.schema.json。
将本案对象写到 $R。
枚举见 config/optimization_and_search_rules.yaml。

- plan_tradeoffs 按 plan_id 说明损益
- 空域写空数组
- baseline_comparisons 绑定历史口径与原文
- 缺基线写空并说明
- failure_modes_and_stop_rules 写阈值、单位、动作
- human_confirmation_items 写责任与前置条件
- claims 按六类顺序编号 C01 至 C06
- 每条 text 单行，附 source_anchor 和 quote
- uncertainty 区分缺失、外推与未校准
- contract_values 补原契约特有字段

~~~sh
python3 -B "$D/tradeoff_and_risk_reconciler.py" --work "$W" --payload "$R"
cat "$W/verified_opt_snippet.md"
~~~

## Step 5 编译

写短评到 $W/draft.md。
交代为什么选择、牺牲了什么和复测方法。
不要把模型预测当实测。
原契约可用 --projection 指定 JSON 或文件。
字段引用格式为 $.candidate_plans。

~~~sh
python3 -B "$D/contract_compiler.py" --case "$C" --work "$W" --output "$O" --draft-report "$W/draft.md" --append-missing-claims
~~~

## Step 6 门禁

~~~sh
python3 -B "$D/consistency_auditor.py" --case "$C" --work "$W" --output "$O"
cat "$O/final_reply_brief.md"
~~~

退出 0 后按 brief 状态回复。
失败查看 $W/gate_report.json，修正源头并重跑下游。

## 速查

|主题|规则|
|---|---|
|有限域|先求交，再按原点和步长取格，最后验耦合|
|温压|摄氏度加 273.15 得 K，MPa 乘千得 kPa|
|浓度|mg/mL 等于 g/L，乘千得 ug/mL|
|探索|latin_hypercube 覆盖稀疏区域|
|三水平|box_behnken 避免全角点|
|轴点|central_composite 面心有界|
|网格|grid_response_surface 比较均值|
|序贯|sequential_surrogate_ucb 兼顾误差|
|版本|P01 稳健，P02 平衡，P03 探索，三选一|
|硬停|费用、机时槽位、轮次试次、越警戒线|
|收敛|连续两轮低增益或不确定度停滞|

## 异常处置

|发现|动作|
|---|---|
|超量程或耐温|剔除并复核浮动上限|
|空域|报差额，零开机点，人工升级|
|累积超支|含对照与准备费重算|
|量纲混用或 Na|隔离错列，保护钠符号|
|无收敛或外推|补阈值并先验证|
|缺对照或重复|补对照并核验批次|
|冒充实测或审批|撤回，列人工确认|
|扫描加密或 XLSX 颜色|复查提取，缺字标注|
|权限不足或工单误表|记录缺口，隔离控制文件|
|门禁退 2|保留富内容 partial，禁止签发|

限有限数值域与线性资源模型。
不代替设备联锁、安全评审或真实采购。
