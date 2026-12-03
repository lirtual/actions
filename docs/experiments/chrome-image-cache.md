# Chrome 镜像缓存对照实验

日期：2026-12-03。结论：不接入，保留直接拉取固定 digest。

[实验 Run 47021049478](https://github.com/lirtual/github-actions/actions/runs/47021049478)，6 个 Job 全部 Success。相同 ubuntu-latest，独立 Runner，同一公开锁定镜像；不访问 Profile 或生产配置。

- Seed: 冷拉取 35s，Docker save 19s，缓存压缩上传约 6s。归档 1221004800 B，缓存 1172356194 B。
- Pull 两个样本：25s / 42s，平均 33.5s。
- Cache 两个样本：恢复 13s / 12s，Docker load 均 25s，端到端 39s / 37s，平均 38s（含步骤开销）。镜像 ID 均与 seed 一致，但原始 digest 引用均不存在。
- 未达到预定至少节省 10s 的接入条件；平均反而慢 4.5s，另有首次创建开销、存储竞争及 digest 身份验证成本。不推广，不继续扩大实验。
- Cleanup Job 143963397263 确认唯一实验 Cache 已删除且回读不存在。因分支事件延迟出现而重复触发的 Run 47021083742 已取消，其 Cleanup Job 143962859095 确认无遗留 Cache。
- 移除实验触发器，保留历史提交 79e8ad093bae9ec1ead0e65c5166197cc226f54f 和运行证据。main、执行仓、生产 Workflow 不变。实际执行仓 Cache 占用仍 Unknown，不影响本次不采用结论。
