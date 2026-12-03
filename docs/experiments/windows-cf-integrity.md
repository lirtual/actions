# Windows cf 已安装目录完整性复验

2026-12-03；[Run 47027889109](https://github.com/lirtual/github-actions/actions/runs/47027889109) 两台独立 windows-latest Runner 的全新安装均与 [种子实验](https://github.com/lirtual/github-actions/actions/runs/47025857364) 的完整目录摘要 `2be0d04c545553ee6bc59dcd23847d4cec0ca69c8022c236e4d92be33d34822b` 一致。两个 Job 均成功；未创建缓存或接触生产凭据。正式候选 #146 在运行任何缓存文件之前比对源码中的该摘要，并保留正常冷安装回退。实验触发器已移除，历史提交与 Run 保留。
