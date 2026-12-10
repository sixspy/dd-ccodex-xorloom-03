# Xorloom（45）— 数控主轴黑匣

**所属领域**：系统与存储  
**子方向**：畸形字节流对抗编解码（定长梳状块 COMB + 异或校验带）

## 启动

```bash
docker compose up -d --build
```

浏览器访问 [http://127.0.0.1:14913](http://127.0.0.1:14913)  
默认账号：`loom01` / `loom01`

本地开发（免容器）：

```bash
pip install -r requirements.txt
set XORLOOM_DB=data/xorloom.sqlite
uvicorn xorloom.app:app --app-dir backend --reload --port 14911
```

## 页面

登录、梳状块投喂、切削迹预览、正式切削册、废块匣、温升内存板

## 测试

```bash
pytest -q
```

## xorloom-03 · 异或校验列错位禁入册（甲路径，唯一结局）

本仓任务编号 **xorloom-03**，主链路固定为甲路径：**异或校验列错位时正式切削册必须零增，错位列拒写并在校验带上点亮**。乙路径（废块隔离 → 重新对齐 → 对齐后仅入账一次 → 错位稿晋升）**未实现、不混用**；废块匣仅保留十五刀通用原因归档。

复现坐标：班次 `LOOM-XOR-6`、块号 `COMB-SHIFT-11`、列偏移已知 `1` 齿（齿记录宽 48，末列锚点列 47，错位带实际列 46，绝对点亮偏移 78/126），入册前行数由 `/api/spindle/formal/count` 实时读取。

**同源唯一裁决**：`backend/xorloom/comb/xor_alignment.py::analyze_alignment`。三个面只认它的裁决：

| 面 | 数据出口 | 错位终态 |
| --- | --- | --- |
| 异或列对齐面 | 投喂响应 / `cut_traces.summary.alignment` / 切削迹预览页校验带 | `code=xor_lane_shift, aligned=false`，错位列红色脉冲点亮 |
| 入册闸面 | `POST /api/spindle/formal/propose`（`spindle/formal_book.py` 闸锁内重算权威）+ `xor_gate_decisions` 台账 | `rejected`，`formal_cuts` 零增 |
| 齐套灯面 | `heatperf/thermal_service.py`（`thermal_samples.alignment_code/verdict_id`）+ 温升内存板页 | 内存 768≤阈 1024 仍 `kit_green=false`，裁决码同源 |

争用（第 13 刀牵连）：入册闸进程内锁 + SQLite busy_timeout；两台织机并发同一错位带，两次投喂/送闸均拒绝，正式册不出现两行。墙钟重放：`/api/cuts/03/replay` 与 `scripts/verify_xorloom_03_live.py` 的 60 次顺序 + 40 次并发重放全部零失败。

一键真实运行验收（需先按上文启动服务于 14911）：

```bash
# 后端回归（31 项，含 tests/test_xorloom_03_path_a.py）
pytest -q

# 真实 HTTP 全口径（登录/五页面/三面同源/争用/墙钟重放），证据落 scripts/evidence/
python scripts/verify_xorloom_03_live.py http://127.0.0.1:14911

# 真实浏览器走查 + 截图（可选；需 Playwright Chromium）
LD_LIBRARY_PATH=/tmp/pwlib/usr/lib/x86_64-linux-gnu \
  python scripts/browser_check_xorloom_03.py http://127.0.0.1:14911
```

也可直接在页面「梳状块投喂」点 **载入 xorloom-03 错位样例** 后点 **执行甲路径一键复现**，或在「温升内存板」点注入错位带采样。

## 帧机理

固定宽度 COMB 头（32 字节）+ 定宽 TOTH 齿记录；末字节为异或校验带。  
非 TLV、非 SLIP/COBS、非分片位图。十五刀见 `CUTS.md`。