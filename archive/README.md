# 历史作答与验收资料

- `q1-submissions.json`：从原练习数据库只读导出的三个会话、全部调试与评分批次，保留 Prompt、thinking 设置、逐次输出、思考和成绩；不包含数据库或冗长 Token ID 数组。
- `q2-practice-export.json`：第二题已保存的作答文件和练习状态。
- `q3-practice-export.json`：第三题正式练习状态；导出时没有用户场次。
- `prompt-tuning-20261017/`：六版 Prompt 与完整/中止的诊断报告。42 次完整调用没有验证出满分版本，不能把单次命中率当成正式成绩。
- `verification-reports/`：独立验收报告，不包括浏览器缓存、SQLite、适配器和模型权重。
- `README-original.md`：原始交付说明，保留历史环境信息。

提交失分分析保留于 `../evidence/`，第二题样例数据保留于 `../q2-data-20261018/`。这些文件是阅读归档，不作为后台可恢复的运行数据库。
