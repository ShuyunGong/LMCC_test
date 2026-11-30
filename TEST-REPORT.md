# 实际验收记录

验收日期：2026-10-15，Windows，本机 LMCC Python。未升级、重装现有 PyTorch 或 Transformers，未使用 Conda base 安装依赖。所有验证写入 verification 目录，正式练习的默认提示词为空、thinking关闭，不消耗正式练习的次数或Token。

## 题面证据

完整提取了 Word 的正文和全部表格，第一题在文档第2～4页，公开输入和标准答案直接从表4生成 public_cases.json。测试逐字重新读取该表并比较。原文件 SHA-256 前后相同，见 evidence/source-manifest.json。目录内没有原始 PDF，无法交叉验证。提取要求与用户核对规则没有实质冲突。

## 规则与持久化测试

`python -B -X utf8 -m unittest discover -s tests -v`：**14项通过**。这些是替身输出测试，不作为真实模型调用证据。

覆盖：空白和超过300 Token的作答调用前拒绝且不计次；大小写、内部空格、全角冒号、标点、额外解释/多行/代码块均不修复；三次0/1/2/3正确的分数分别为0/0/10/10；不满三次禁止计分；thinking正常分离、无分隔符的非思考回答、未结束思考及长度截止；完整五点调用和20次限额；评分保留额度和边界余额拒绝；锁定后拒绝更改；提交不调用；30次独立评分调用；同提交不许重跑；数据库重建Service实例后保留作答、次数、用量、锁定及最终结果；并发动作拒绝；故障留存已完成调用、在途用量未知并暂停；显式新建保留旧记录；提交前不向API发送自建输入；配置指纹变更禁止旧会话继续运行。

## 真实 Qwen 模型验收

报告：`verification/real-20261015-103144/report.json`；完整请求和生成Token ID保存在同目录 practice.sqlite3；thinking单次原始记录在 thinking-call.json。

- 官方仓库 `Qwen/Qwen3-0.6B`，revision `c1899de289a04d12100db370d81485cdf75e47ca`。
- 权重SHA-256：`f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b`，与官方文件页一致。分词器、模板及其他文件哈希完整记录于模型清单与每会话runtime。
- Python 3.12.12 / torch 2.4.0+cpu / transformers 4.55.0 / tokenizers 0.21.4。
- 最终兼容配置：CPU float32、1线程、eager；本进程设置 ATEN_CPU_CAPABILITY=default、MKL_ENABLE_INSTRUCTIONS=SSE4_2、OMP_NUM_THREADS=1、MKL_NUM_THREADS=1。采样参数按Qwen建议并固定，最多768新Token，未逐次重置种子。
- **5个官方公开输入的真实调试完整完成**：174 Token，生成合计耗时11.423秒。
- **1次额外真实thinking调用完成**：输入21 Token、生成110 Token，思考与最终答案成功分离，以EOS正常结束，生成耗时28.930秒。该独立链路验证调用也记录其131 Token，没有伪称零用量。
- **30次真实最终评分调用完整完成**：每点3次，全部重新调用generate；累计1059 Token、生成合计耗时64.847秒。
- 同一模型实例贯穿上述36次调用，无重复加载；首次模型加载8.217秒。
- 调试和正式评分验证会话共记账1233 Token，额外thinking链路131 Token另有完整记录；总验证用量1364 Token。默认正式练习不承担这些用量。
- 精确比对每个完整请求Token ID与仅包含临时系统文本、当前输入的官方聊天模板结果；未附加分类说明或标准答案。生成Token数等于实际输出ID数。
- 验证文本仅为通用链路检查，不是分类参考Prompt。模拟分类分数为0，符合严格判分；不把它描述为分类作答效果测试。通过的是实际调用、隔离、复用、记录与评分流程。
- 重新创建后端Service后，锁定状态、1233用量及该提交最终结果完全一致。

官方权重校验来源：[固定revision文件页](https://huggingface.co/Qwen/Qwen3-0.6B/blob/c1899de289a04d12100db370d81485cdf75e47ca/model.safetensors)。本地采样参数依据：[Qwen官方模型卡](https://huggingface.co/Qwen/Qwen3-0.6B#best-practices)。

## 真实浏览器验收

隔离无头Chrome实际加载后端页面并执行按钮操作，报告为 `verification/browser-report.json`，截图为 browser-ready.png 与 browser-locked.png。默认空Prompt、thinking默认关；长度提示与按钮禁用；保存草稿、切换thinking后刷新恢复；提交后输入框锁定；锁定后刷新仍锁定；提交不扣Token；新建独立练习恢复空白并保留旧会话；没有JavaScript异常。HTTP接口的空白/超长拒绝、错误会话令牌拒绝也通过。界面测试使用verification/http数据库。

Windows start.cmd 的 --help入口已实际通过，固定使用LMCC解释器，不依赖裸python或Conda。路径引用使用双引号和%~dp0，含空格路径无须改PATH或执行策略。

另将同一启动入口与实际应用模块复制到 `verification/launcher path with spaces`，从含空格的绝对路径执行start.cmd --help同样通过。默认正式记录已完成一次启动检查，提示词仍空、thinking关闭、用量0、调试已用0、未提交；检查后停止后台服务。

真实后端进程两次启动/停止的验收也通过，见 `verification/restart-report.json`：使用已完成真实评分的验证数据库，两个不同进程读到同一会话ID、已锁定提示词、调试已用1次、用量1233 Token与同一最终结果；两个进程均拒绝重复评分。验证使用的临时服务已停止。

## 发现并处理的问题与边界

初次使用默认CPU指令/多线程配置及SDPA时出现NaN，eager虽返回有限数值仍有错误归约、无效重复生成。诊断发现torch归约与Python列表统计不一致；使用保守CPU指令及单线程组合后统计一致，Qwen正常生成、终止并完成上述验收。未单独证明哪一个底层指令或线程开关是最小原因，因此固定的是完整已验证组合。失败和中断的早期验证会话保留且标为暂停/未知用量，不计为通过，也未复用其输出。

官方隐藏五点、固定生成配置、分词器revision、正文特殊Token计数口径、时限和故障后台核对均未公开，无法完整复现。本地自建五点不是官方隐藏点，合计分仅称“本地模拟总分”。长度和故障边界主要用替身测试；真实thinking验收是正常完成的样本，没有把合成截断案例冒充真实模型截断。CPU速度随输入、thinking、系统负载而变化，以上耗时仅为本次实测。
