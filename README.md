# LMCC_test

LMCC 本地模拟机试：校园信息分类、括号序列 LoRA 训练和 TodoMVC 作业安排。提供本地练习页面、锁定提交、评分记录及历史作答分析。

## 环境与安装

建议使用 **Python 3.12**。模型、虚拟环境、密钥和运行记录不随仓库分发。

Windows PowerShell，在仓库根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

第一、二题使用本地 Qwen3-0.6B。下载脚本固定到原练习使用的 revision，支持校验和断点续传：

```powershell
.\download-model.cmd
```

默认下载到仓库内 `models/Qwen3-0.6B`，约 1.5 GB。已有模型可设置环境变量后复用；目录须有脚本生成的 `download-manifest.json`：

```powershell
$env:LMCC_MODEL_DIR = 'D:\models\Qwen3-0.6B'
```

## 启动

```powershell
.\start.cmd
# 或直接打开第三题页面
.\start-todomvc.cmd
```

浏览器默认打开 `http://127.0.0.1:8765`。可加 `--port 8766`、`--no-browser`、`--data-dir D:\lmcc-records`。入口依次选择 `LMCC_PYTHON` 指定的解释器、仓库 `.venv`、Windows `py -3.12`、PATH 中的 `python`，无需原来的 LMCC-IDE 或固定盘符。

其他系统可直接运行 `python -B -X utf8 app.py`；原始验收环境为 Windows，第三题需要可用的 Docker Linux 引擎和 Chromium 浏览器。

## 第三题配置

第三题使用 `Qwen/Qwen3.5-35B-A3B` 的 OpenAI 兼容 API，不下载 35B 权重。设置以下环境变量：

```powershell
$env:LMCC_API_BASE_URL = 'https://你的服务商地址/v1'
$env:LMCC_API_MODEL = 'Qwen/Qwen3.5-35B-A3B'
$env:LMCC_API_KEY = '你的密钥'
```

也可把 [.env.example](.env.example) 复制为根目录 `key.env` 并填写三项。程序读取 `key.env` 或 `LMCC_KEY_FILE` 指定的文件；不会自动读取 `.env.example`。环境变量优先，密钥不进入前端或 Agent 工作区。

第三题的工具运行在断网 Docker 容器中，需预先准备镜像：

```powershell
docker pull ubuntu:22.04
```

安装 Chrome/Edge 并启动 Docker Desktop 的 Linux 引擎。Docker 不可用时拒绝启动该题的工具执行。仓库保留了第三题所需的固定分词器、离线样式和 TodoMVC 初始项目，无需下载它们即可使用。

| 配置项 | 默认或用途 |
|---|---|
| `LMCC_PYTHON` | Windows 启动器使用的 Python 完整路径 |
| `LMCC_MODEL_DIR` | `models/Qwen3-0.6B`；下载器和后端共用 |
| `LMCC_KEY_FILE` | 仓库根目录 `key.env` |
| `LMCC_API_BASE_URL` / `LMCC_API_MODEL` / `LMCC_API_KEY` | 第三题 API 配置 |
| `LMCC_BROWSER_PATH` | Chrome/Edge 完整路径；未设置时自动查找 |
| `LMCC_DOCKER_PATH` | Docker CLI 完整路径；未设置时自动查找 |
| `LMCC_SOURCE_DOCX` | 可选：原始题目 Word，用于原文一致性测试 |

## 三题说明与保留资料

- [第一题评分和限额说明（原始交付文档）](archive/README-original.md)
- [第二题操作说明](Q2-README.md) 与 [验收报告](Q2-TEST-REPORT.md)
- [第三题操作说明](Q3-README.md) 与 [验收报告](Q3-TEST-REPORT.md)
- [历史 Prompt、成绩和提交记录](archive/q1-submissions.json)
- [第一题提交失分分析](evidence/q1-submission-review-20261017.md)
- [Prompt 修改试验](archive/prompt-tuning-20261017/comparison.md)
- [第二题 100 条训练数据](q2-data-20261018/train.jsonl) 与 [参数](q2-data-20261018/training_params.json)
- [归档索引](archive/README.md) 与 [题面核对](evidence/requirements-audit.md)

历史验收文件中的 `E:\LMCC` 等路径表示当时的运行环境。当前启动配置以本 README 为准。历史成绩是本地模拟成绩；官方隐藏测试没有公开。

## 验证

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
```

规则和状态机测试使用替身；LoRA 保存/重载测试需要安装 PyTorch 和 safetensors。原始 Word 对照测试在设置 `LMCC_SOURCE_DOCX` 后启用。真实模型、训练、浏览器和 API 验证脚本位于根目录；它们可能耗时、写入独立验证记录或产生服务商用量，按需运行。

运行记录写入 `records/`，独立验证写入 `verification/`。两者及模型、密钥、权重、缓存均由 `.gitignore` 排除。需要保留的 Prompt、成绩及分析以可阅读的 JSON/Markdown 导出到 `archive/` 和 `evidence/`。

## 第三方资源

TodoMVC 来源与固定提交见 [q3/initial/SOURCE.md](q3/initial/SOURCE.md)，原始 MIT 许可保留于 [q3/upstream/license.md](q3/upstream/license.md) 和 [q3/initial/LICENSE](q3/initial/LICENSE)。Qwen 分词器来源、revision 与哈希见 [q3/tokenizer/manifest.json](q3/tokenizer/manifest.json)，其许可证一并保留。
