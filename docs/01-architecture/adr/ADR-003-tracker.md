# ADR-003：边缘跟踪自实现 IoU 关联（ByteTrack 精神），不引入 AGPL

- 状态：Accepted（M0）
- 背景：多目标跟踪（MOT）开源 SOTA 多为 AGPL-3.0（YOLOv12-BoT-SORT-ReID 等），商用与合规隔离要求（AGENTS.md §4）禁止引入。
- 候选：A. 自实现 IoU+速度预测+状态机；B. AGPL MOT 库进程隔离调用；C. 不要边缘跟踪（检测直传云）。
- 决策：A。M1 场景目标 ≤3、无遮挡竞争，IoU 关联 + 匀速预测 + tentative/confirmed/coasting 状态机（约 120 行）足够；边缘跟踪的价值（coasting 跨漏检间隙、track_id 稳定性）靠 C 无法验证。B 的进程隔离复杂度在 M1 不值。
- 后果：+ 零许可风险、参数全可控（评测需要）；− 重新实现成熟算法，M2 高密度场景需重评（届时升级 SORT/DeepSORT 思路仍自研）。
