# P1 阶段验收报告 — 审批角色门禁与电子签名

| 项目 | 内容 |
|---|---|
| 验收阶段 | P1（审批链闭环） |
| 验收日期 | 2026-12-04 |
| 验收基线 | `main` @ `7a5845f` |
| 验收结论 | **通过** |

---

## 1. 验收范围

P1 阶段目标：把桌面端关键审批动作从「自由文本记录」升级为「可归责身份 + 角色门禁 + 绑定内容的电子签名」，并让门禁与评审中心消费签名有效性。

| 编号 | 交付项 | 提交 | 状态 |
|---|---|---|---|
| P1-A1 | 评审签批增加角色门禁与电子签名 | `79738b1` | 通过 |
| P1-A2 | 评审质量门禁消费电子签名有效性（先签后改 → stale） | `1d70b22` | 通过 |
| P1-B1 | QA 审计签批角色门禁与电子签名 | `03dc11a` | 通过 |
| P1-B2 | 统一审批签名器覆盖风险验收 / 问题验证 / 变更请求批准 | `82ce14b` | 通过 |
| P1-C | 暴露 G1/G2 基线人工签批到桌面 API 与门禁看板 | `d0c1d08` | 通过 |
| P1-D | 评审中心逐文件签批与「产物变更需重签」提示 | `7a5845f` | 通过 |

---

## 2. 验收准则与证据

### AC-1 审批动作可归责
- 评审、QA 批准、风险验收、问题验证、变更请求批准、G1/G2 基线签批均从登录身份解析签批人，不再信任客户端自报。
- 启用认证但无可校验身份时返回 `401`（fail closed）；本地免登录模式归责到 `local-dev` 管理员。
- 证据：`_desktop_user`、`_review_actor`（`src/yuleosh/api/desktop.py`）。

### AC-2 角色门禁
- 审批动作统一走 RBAC `review.approve` / `review.reject`，仅 `admin` / `reviewer` / `quality_manager` 可签批。
- `developer` 等角色返回 `403` 并给出所需角色说明。
- 证据：`_authorize_review_action`；用例 `test_decision_requires_approver_role`、`test_approval_requires_approver_role`、`test_risk_close_requires_approver_role`、`test_verification_requires_approver_role`、`test_cr_approval_requires_approver_role`、`test_signoff_requires_reviewer_role`。

### AC-3 电子签名绑定内容，先签后改即失效
- 新增统一签名器 `src/yuleosh/desktop/signature.py`：`content_digest` / `build` / `state`。
- 签名记录签批人、角色、时间与内容 SHA-256；签批后内容变更 → `signature_valid=false`、`content_changed=true`，需重签。
- 评审质量门禁对「最新签批 + 变更产物」判定 `stale`，总体结论不因失效签名而变绿。
- 证据：`signature.py`；`_quality_review_gate`、`_list_reviews`；用例 `test_stale_signature_blocks_review_gate`、`test_signature_invalidated_when_artifact_changes`、`test_signature_invalidated_when_audit_content_changes`。

### AC-4 G1/G2 基线人工签批
- 新增 `/api/v1/desktop/projects/{id}/signoffs` 与 `/signoffs/{gate}`（GET/POST），复用 `evidence/signoff.py`。
- 签批绑定基线产物 SHA-256；agent 身份不可签批；支持基于 agent 预审建议签批与否决覆盖理由。
- 签批产物限制在工程目录内，路径越界 / 缺失 / 非法 gate 返回 `400`。
- 证据：`_dispatch_signoffs`；用例 `TestSignoffs`（4 项）。

### AC-5 UI 可见与可操作
- 质量门禁看板新增 G1/G2 卡片：验签状态、签批人、agent 预审建议，支持就地批准/退回。
- 评审中心新增行内「签批 / 重签」，产物变更时显示醒目提示条。
- QA、风险、问题、变更请求详情展示签名人与有效性。
- 证据：`quality-gates-dialog.tsx`、`review-center-dialog.tsx`、`qa-audit-dialog.tsx`、`project-mgmt-dialog.tsx`、`issue-tracker-dialog.tsx`、`change-request-dialog.tsx`。

### AC-6 无回归
- 后端桌面 API 用例全量通过；前端类型检查、Lint 与 Jest 全量通过。

---

## 3. 自动化验证结果

| 检查项 | 命令 | 结果 |
|---|---|---|
| 后端桌面 API | `python -m pytest -p no:randomly -o addopts="" tests/test_desktop_api.py -q` | **182 passed** |
| 前端类型检查 | `npx tsc --noEmit` | **0 error** |
| 前端 Lint | `npx eslint <changed files>` | **0 error** |
| 前端单测 | `npx jest --silent` | **235 passed / 29 suites** |
| 主分支同步 | `git ls-remote origin refs/heads/main` | `7a5845f`（与本地一致） |

---

## 4. 主要变更文件

**后端**
- `src/yuleosh/desktop/signature.py`（新增，统一签名器）
- `src/yuleosh/api/desktop.py`（门禁分发、验签状态、G1/G2 端点）
- `src/yuleosh/desktop/qa.py`
- `src/yuleosh/desktop/project_mgmt.py`
- `src/yuleosh/desktop/issues.py`
- `src/yuleosh/desktop/change_control.py`

**前端**
- `frontend/src/components/desktop/review-center-dialog.tsx`
- `frontend/src/components/desktop/quality-gates-dialog.tsx`
- `frontend/src/components/desktop/qa-audit-dialog.tsx`
- `frontend/src/components/desktop/project-mgmt-dialog.tsx`
- `frontend/src/components/desktop/issue-tracker-dialog.tsx`
- `frontend/src/components/desktop/change-request-dialog.tsx`

**测试**
- `tests/test_desktop_api.py`
- `frontend/src/__tests__/review-center-dialog.test.tsx`
- `frontend/src/__tests__/qa-audit-dialog.test.tsx`
- `frontend/src/__tests__/project-mgmt-dialog.test.tsx`
- `frontend/src/__tests__/quality-gates-dialog.test.tsx`

---

## 5. 遗留风险与后续建议

| 风险 | 影响 | 建议 |
|---|---|---|
| 桌面本地免登录模式固定归责为 `local-dev` 管理员 | 单机场景可接受，多用户/受监管场景归责粒度不足 | 生产启用认证，按真实账号签批 |
| 签名为 SHA-256 内容摘要绑定，非非对称密钥签名 | 可检测篡改与先签后改，但不提供密码学意义上的不可否认性 | 如需法律级不可否认，引入 PKI/HSM 或时间戳服务 |
| 非 git 工程无法自动打签批 tag | 缺少外部时间锚点，但不影响本地验签 | 受监管交付工程纳入 git 管理 |
| 本次以单元/组件测试为主 | 未覆盖跨页面端到端浏览器验收 | 发布前补一次桌面端 E2E 冒烟 |

---

## 6. 验收结论

P1 阶段六项交付全部完成，验收准则 AC-1 ~ AC-6 均有代码与自动化测试证据支撑，主分支验证通过。**予以验收通过**，遗留风险纳入后续版本跟踪。

| 角色 | 姓名 | 日期 |
|---|---|---|
| 验收人 |  |  |
| 开发负责人 |  |  |
| 质量负责人 |  |  |
