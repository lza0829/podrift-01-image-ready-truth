# 就绪真源架构决定

本仓库在镜像就绪问题上只贯彻一臂：

> **以镜像轨物化就绪戳 `images.ready_at` 为唯一真源。**

## 口径

- `images.ready_at IS NOT NULL` 是唯一就绪判定。
- 启停写口在 `BEGIN IMMEDIATE` 事务内读取该戳，并在同一事务内写：
  - 启停单与事件痕；
  - 舱体当前 `image_id/run_state`；
  - 配额变动。
- 拉取推进在同一事务内写层进度、`pull_state`、`ready_at` 与事件痕；任何后半段异常都会回滚整笔。
- 舱体镜像列、`/api/舱体`、`/api/对读` 和镜像轨全部使用同一个 `ready_at` 谓词。
- 事件表只是附件。允许用戳重放/修正读投影中的 `pull_state` 等派生字段，但**不得用事件重放覆盖、推断或补写已选定的 `ready_at` 真源**。
- `start_orders.decision_ready_at` 只保存开票当时看到的戳快照，供审计“当时为何拒/成”；当前是否就绪仍以 live JOIN 的 `images.ready_at` 为准。
- 同一已运行舱体、同一目标镜像的重复启动按幂等成功处理，不在锁外重复加配额。

## 分歧结论

在本臂下，“镜像轨已经刷出 `ready_at`，启停仍以镜像未就绪拒绝”**不合法**。

若 `pull_state='已就绪'` 但 `ready_at IS NULL`，这是脏派生状态：所有读侧将其投影为未就绪，并可把 `pull_state` 纠正回“拉取中”；它不构成已就绪。

另一可行臂是以落成时目标镜像事件重放为真源、把 `ready_at` 当缓存；本仓库不采用，也不同时维护那套口径。

## 核验路径

1. `GET /api/镜像` 或 `GET /api/镜像/{id}/就绪戳` 查看并点开就绪戳。
2. `GET /api/启停单` 对照 `target_image_id/target_ready_at`。
3. `GET /api/舱体` 对照当前 `image_id/ready_at`。
4. `GET /api/对读` 对照 `current_image_id`、`target_image_id` 与 `image_cell`。
5. 成功启动后：就绪戳、单目标镜像、舱体当前镜像、对读格必须是同一个镜像且同一个戳。
6. 未就绪被拒时允许单目标与舱体旧镜像不同，但对读格必须并列标明“当前”和“最新单目标”，不得把二者混成一套就绪账。

夹具见 `backend/tests/test_readiness_truth.py`，覆盖先拉后启、先启后拉、双人并发推进/启动、半截写失败回滚和脏戳口径。
