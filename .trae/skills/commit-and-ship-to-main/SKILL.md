---
name: "commit-and-ship-to-main"
description: "End-to-end: commit changes on the feature branch with a semantic message, push it, then cherry-pick onto main, verify, push origin/main, and restore the branch. Invoke when the user asks to ship/publish work to main (commit + push + merge)."
---

# Commit & Ship to main

端到端把当前工作区的改动送到 `main`：在功能分支上语义化提交 → 推送功能分支
→ cherry-pick 到 `main` → 复跑校验 → 推送 `origin/main` → 切回功能分支。

本技能是 `cherry-pick-to-main` 的前置+串联：后者假设"提交已在功能分支上"，
本技能覆盖从"工作区有未提交改动"开始的完整链路。

## 适用场景

- 用户说「提交并推送，然后合到 main / cherry-pick 到 main / 发布到 origin/main」
- 用户说「把这个改动 ship 出去 / 合到主分支」
- 工作区有已验证的改动，需要走完 commit → push feature → merge 到 main

## 前置检查（必须先做）

```bash
git status --short                 # 看清所有未提交改动
git branch --show-current          # 当前应在功能分支，记下来
git show --stat HEAD               # 确认上一个提交是否就是本次改动，避免重复提交
```

**关键：范围确认。** 自动备份会把多个不相关改动打进同一个 `feat: update workspace`
提交（例如用户在 `cli/main.py` 的改动 + 你的测试修复）。cherry-pick 前必须用
`git show --stat <commit>` 核对改动面——只摘本次要发布的提交，不要把无关用户编辑
一并带进 main。若源提交混入了无关改动，不要整提交摘；改为在 main 上单独构造
只含目标文件的提交。

## 执行步骤

### 1. 在功能分支上提交（语义化）

新 shell 往往没有 git 身份，显式带上：

```bash
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" \
  commit -m "<type>(<scope>): <description>" -m "<body>"
```

- 用 conventional commit（`feat` / `fix` / `docs` / `test` / `refactor`）。
- 只 stage 本次相关文件（`git add <paths>`），不要 `git add -A` 把无关改动捎上。
- 若改动已被系统自动提交为 `feat: update workspace`，**改写信息**：
  `git commit --amend -m "<语义化信息>"`。

### 2. 推送功能分支

```bash
git push origin <feature-branch>
```

- 若此前做过历史整理（squash / amend）导致非快进，用
  `git push --force-with-lease=refs/heads/<branch>:<expected>`，**仅限功能分支，
  绝不对 main 强推**。
- 用 `git ls-remote origin refs/heads/<branch>` 确认真实远端 HEAD（本地
  `origin/<branch>` 跟踪引用可能过期）。

### 3. Cherry-pick 到 main 并校验

调用 `cherry-pick-to-main` 技能处理此环节，要点：

```bash
git checkout main
git merge --ff-only origin/main        # 对齐最新远端
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" \
  cherry-pick <commit>                 # 带身份
```

冲突处理（本仓库常见）：
- `cli/main.py` 冲突常因多个子命令块在同一位置插入 → **两边都保留**，按顺序拼接。
- HEAD 侧为空 = main 缺少整段能力，取 theirs；取后核对新增引用的 import / 字段
  在 main 上都存在（纯动态属性一般没问题，`dataclass`/`__slots__`/pydantic 需补字段）。
- 解决后 `git add <file>`，再 `git cherry-pick --continue --no-edit`。
- cherry-pick 完成后若信息是 `feat: update workspace`，`git commit --amend` 改成语义化。

main 上复跑相关测试（必须全绿）：

```bash
PYTHONPATH=src python -m pytest -o addopts="" -p no:cacheprovider <相关测试路径> -q
```

**对既有失败的判定**：若某测试在 main 合并前基线、功能分支、合并后都以同样方式失败，
说明是过期断言/已知问题，不是本次引入——记录并说明，不阻塞合并，但不要顺手修无关
问题（除非用户要求）。

### 4. 推送 main 并恢复现场

```bash
git push origin main                       # 不要强推 main
git checkout <feature-branch>              # 切回，避免后续改动落在 main
git ls-remote origin refs/heads/main       # 确认远端 HEAD = 本地结果
git status --short                         # 应为空
```

## 完成报告

向用户报告：

- 功能分支提交 hash（语义化后的）
- main 上的提交 hash、远程 main 区间（如 `e3c6f3ce..58818e0b`）
- 改动文件数
- 验证数字（X passed）
- 冲突处理说明（如有）
- 范围确认结论：本次只带入了哪些文件，未带入哪些无关改动

## 已知坑点

| 现象 | 处置 |
|---|---|
| `git commit` 报身份缺失 | 用 `git -c user.name=... -c user.email=...` 内联指定 |
| push 后 `origin/<branch>` 仍显示旧值 | 跟踪引用未刷新，以 `git ls-remote` 为准 |
| 源提交含无关用户改动 | 不整提交摘；在 main 上构造只含目标文件的提交 |
| 多次 amend 后 hash 变化 | 每次推送/报告前用 `git rev-parse HEAD` 取最新 hash |
| main 是无共同祖先的快照分支 | 不要 merge 全分支，按提交 cherry-pick |
