# LMCC 本地模拟机试

项目：`E:\LMCC\campus-practice`。现支持第一题“校园助手的信息分类”、第二题“括号序列判定”和第三题“TodoMVC 作业安排”。启动后从顶部导航切换题目。第二题见 [Q2-README.md](Q2-README.md)，第三题直接双击 **start-todomvc.cmd**，操作见 [Q3-README.md](Q3-README.md)，验收见 [Q3-TEST-REPORT.md](Q3-TEST-REPORT.md)。三题状态、分数和规则分别保存，下文为第一题说明。

第一题题面来源与逐条核对见 [requirements-audit.md](evidence/requirements-audit.md)。题库和 LMCC-IDE 均不需要修改。

## 启动

双击项目内 **start.cmd**，浏览器会打开 `http://127.0.0.1:8765`。或在 LMCC-IDE 打开本项目目录，在 PowerShell 终端执行：

```powershell
& 'E:\LMCC\campus-practice\start.cmd'
```

升级后若旧启动窗口还在运行，请先等待本轮任务完成，再关闭旧窗口重启；Python后端需要重新启动才会载入新增题目。

启动入口始终调用 `E:\LMCC\LMCC-IDE\python\python.exe`，支持项目路径含空格，不依赖 Conda/PATH，不需要改执行策略。首次校验模型与加载分词器需要几秒；首次评测会加载一次模型，之后复用。第一、二题使用本机 CPU，不调用付费 API；第三题使用已有 key.env 中的模型 API。启动窗口请保持打开。

若8765端口已被占用，可显式指定另一端口：

```powershell
& 'E:\LMCC\campus-practice\start.cmd' --port 8766
```

## 模型与依赖

默认模型目录：`E:\LMCC\models\Qwen3-0.6B`。下载脚本只访问官方 `Qwen/Qwen3-0.6B` 仓库，首次解析 revision 后固定在 download-manifest.json；记录所有文件 SHA-256，已有校验通过文件直接复用，未完成传输保留 `.part` 供续传。没有自动升级或安装库的操作。

缺少模型时双击 **download-model.cmd**（需联网），完成后再启动。当前下载固定 revision：`c1899de289a04d12100db370d81485cdf75e47ca`。权重约1.50GB，完整目录稍大；CPU float32加载后还需要运行内存。启动和评测只用本地文件，不联网。

若自行放入已有模型，必须保证它来自相同官方revision并有匹配的下载清单；下载脚本不会覆盖无法验证来源的现有文件。更换模型路径时同步修改 engine.py 的 MODEL_DIR 与 model_setup.py 的 MODEL。更换模型、分词器、配置或测试后，旧会话拒绝继续评测；可恢复原环境或显式新建会话。

所需环境已具备：Python 3.12.12、PyTorch 2.4.0+cpu、Transformers 4.55.0，以及随其安装的 tokenizers/huggingface_hub/safetensors。HTTP、SQLite、测试均用 Python 标准库，不需要 Flask、Streamlit、python-docx 或额外部署。未修改 Conda base 或 IDE 依赖。

## 如何练习

1. 在“你的 System Prompt”文本框填写自己的提示词，默认空白。页面显示 tokenizer 实际计数。thinking 默认关，可自行选择。没有参考提示词、答案推荐或自动优化。
2. “保存草稿”只保存文本和设置，不调用模型。空白或超长草稿可保存，但调试和提交会拒绝。
3. “公开调试5点”调用真实 Qwen 五次，每条仅传本次系统提示词与该条输入。显示原样最终答案、标准答案、对错、正文/输入/生成 Token、耗时，以及可展开的思考和原始输出。
4. 满意后“最终提交并锁定”。只锁定，不调用模型。锁定后不能改提示词或 thinking。
5. 单独点击“模拟考后统一评分”。10点分别3次真实调用，至少2次正确才得该点10分。结果永久记录，同一提交不能再次评分。公开调试分数与最终成绩分开显示。
6. 再练习时显式点击“新建独立练习”，旧记录保留。刷新、切换thinking、修改提示词、关浏览器或重启均不清空限制。

思考与最终答案共用768新生成Token；按 Qwen控制Token分离，不搜索正确标签、不修复格式。仅删除末尾确实用作终止符的Token，其他特殊文本保留。长度截止时若未结束思考或没有完整合法最终答案，该次判错。

## 预算和记录

`records/practice.sqlite3` 保存正式练习会话、草稿、锁定快照、批次、逐次输出、完整请求/生成Token ID与用量。`records/runtime.json` 保存实际库版本、模型revision、分词器和聊天模板哈希、运行配置。浏览器轮询显示真实已完成调用数和当前实际生成Token，没有虚构百分比。重复点击和并行程序均有保护。

公开调试先以每次最坏768新Token检查整批预算，并保守预留30次最终评分额度。可能在余额尚未归零时停止调试，这是本地约定。实际只扣完整输入与实际生成。答错、截断同样计次计量。每次输入先持久记账，完成调用后原子保存输出与生成用量。

评测期间可关闭浏览器，后端继续运行。**请等评测结束再关闭后端**。接口故障、异常或进程中断会保留已完成结果；若存在在途调用，记录已知输入用量并标记生成用量未知、暂停会话，余额显示“待核对”，不会虚构零用量、错误答案或允许重新评分挑高分。无法可靠恢复的暂停会话保留作审计记录，可新建练习；不提供伪造核对/清零按钮。

完整备份应先在空闲时关闭后端，再复制整个 records 目录（包括可能存在的SQLite WAL文件）。不要在运行中手工修改数据库或清理记录。

## 与官方的差异

- 输入来源是本目录的“例题文档”，没有找到原始PDF，无法交叉确认Word转换遗漏。详细证据见 evidence。
- 官方隐藏5点未公开，本地用自建5点加测，提交前页面不显示也不运行。公开50分、自建50分合计仅称“本地模拟总分”，不是官方成绩。
- 官方生成参数、tokenizer revision、正文特殊Token口径、考试时长未公布。此处固定本地配置，采用Qwen建议采样参数，1线程CPU float32、eager注意力，并在本进程固定保守CPU指令配置（ATEN_CPU_CAPABILITY=default、MKL_ENABLE_INSTRUCTIONS=SSE4_2、OMP_NUM_THREADS=1、MKL_NUM_THREADS=1）。不能保证模型输出或分数与官方平台一致。
- 第一题保留评分额度采用保守上界；故障时暂停并留档，没有官方后台的用量核对服务。第二题另有独立的真实LoRA训练流程，不套用第一题限额；第三题有独立的40分钟考试、真实API编程Agent与提交后自动公开评分，详细差异见Q3-README.md。

## 验证

规则和状态机测试（使用替身输出，不作为真实模型证据）：

```powershell
& 'E:\LMCC\LMCC-IDE\python\python.exe' -B -X utf8 -m unittest discover -s 'E:\LMCC\campus-practice\tests' -v
```

独立真实模型验收（五点调试+一次thinking，附加`--full`再运行30次真实评分）：

```powershell
& 'E:\LMCC\LMCC-IDE\python\python.exe' -B -X utf8 'E:\LMCC\campus-practice\verify_real.py' --full
```

验证只使用verification目录，正式records不扣次数、不填提示词。验证中的通用临时文本只检查链路，不提供分类作答提示词。结果见verification中的report.json及数据库；实际交付验收情况见 TEST-REPORT.md。
