# Windows cf CLI 缓存对照实验

2026-12-03。源仓 base 35363a74，独立实验分支；[Run 47025857364](https://github.com/lirtual/github-actions/actions/runs/47025857364) 全 8 Job Success。Windows-latest 独立 Runner、Node v22.23.5、相同原有安装脚本 cf@1.0.0-rc.1。仅公开 npm 包，不注入生产凭据，不调用真实外部 cf 操作。

| 方法 | 样本 1 | 样本 2 | 平均 |
|---|---:|---:|---:|
| 冷安装及验证 | 45.016s | 61.968s | 53.492s |
| npm _cacache + prefer-offline + 安装及验证 | 41.949s | 39.520s | 40.7345s |
| 已安装目录恢复 + 完整文件 manifest 校验 + 版本执行验证 | 13.263s | 10.892s | 12.0775s |

上述均含 restore、step 开销和验证，不包含 Runner 调度/checkout；Seed 冷安装 28.64s（单独计时，不纳入对照平均）。npm 缓存 65130766 B；已安装目录 58059714 B。缓存结果均使用同 Node 版本及精确当次 key；prefix 恢复在运行 cf 前，与 seed job 独立输出的完整文件 SHA-256 manifest 一致。npm 缓存平均少12.76s（23.85%），prefix 平均少41.41s（77.42%）。小样本，不能作为稳定生产收益；Windows #144 生产 CLI 60.1s、并行重叠15.4s，prefix 有机会消除大部分剩余等待，但需生产端到端验证。

决策建议：优先评估已安装 CLI 缓存作为候选，保留正常冷安装 fallback，限定 Windows、固定版本、架构、Node/安装契约，严格只缓存 npm prefix，不含 auth、HOME、profile、其他凭据。恢复后执行前须有来自独立可信来源的完整性依据，不把缓存自带 manifest 或 cf --version 当作可信证明；沿用 Spec #93 安装/验证早于 Secret 激活。若最低成本可信复用无法实现，退回 npm 下载缓存或现行安装，不新增发布服务。本实验不授权正式接入或生产变更。

回收：Cleanup 143979359499 两个精确 Run cache 删除且回读不存在；移除实验触发器及脚本（历史提交 8aa0b0b645c381a16f2b1a0dcd969fb12b23a114 和 Run 保留）。源码 main、执行仓、Published Workflow 不变。
