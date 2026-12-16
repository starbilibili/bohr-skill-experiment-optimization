# 合成演练

在提交包根目录执行 python3 -B examples/run_minimal_demo.py 或追加 --stdlib-only。
脚本在临时目录复制 minimal_case，读 minimal_case_replay.json，先运行常规协议，再加入备选高温下限制造冲突。
打印两组指纹后清理临时目录。sample_outputs 只示意格式，不参与计算。
试点 CSV 使用 ASCII 公共子集与 CRLF，degC 表示摄氏度，兼容 UTF-8 和 GB18030。
文献表为带 BOM 的合成 TSV。所有数值均为教学假设，不对应真实实验或正式评测。
