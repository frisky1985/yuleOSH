# 发布计划（SPL.2）

## 发布范围

- 发布版本：`unversioned`。
- 发布会话：`run-20261207-010336`。
- 范围：本轮流水线产出的全部受控工作产物。

## 发布准则

- 所有硬门禁通过（`worst_gate_status = passed`）方可批准发布。
- 发布清单中的每个文件必须有 SHA256 摘要，摘要不符即拒绝发布。
- 未验证门禁（not-run / stale / skipped）不得被表述为已通过。
- 批准状态只能由人修改，流水线默认「待批准」。

## 发布清单

- 门禁快照：不可用，worst = `not-run`。
- 发布产物：68 个。

| 产物键 | 路径 | SHA256 |
|:---|:---|:---|
| acq1-preparation | docs/acquisition-plan.md | `bb8c667308bc7492097ac825bfe31a62efdac014890b22bfa60bebbb5d05145d` |
| acq2-review | docs/supplier-selection.md | `32ccdd882372301af6a8c1ac48afcdd4a21236aa5d65a4eede4afba88a0421db` |
| acq3-contract | docs/contract-agreement.md | `d5371edff268e7d8e4103b6fc1e9339c59de99ebf490f49ee49b399748b3010b` |
| acq4-monitoring | docs/supplier-monitoring-report.md | `8ec07e45cca07151eb76fe89566f412363738c0c3ef100c7acefed3af876535d` |
| arch-review | .osh/sessions/d21cb0a7f8ab/arch-review.json | `3998a6b1a0ba3c12bc835e9eab5eca2def828b2b22d3847cb4dddb1f65800f05` |
| architecture | .osh/sessions/d21cb0a7f8ab/architecture.md | `59c7bd5c50ef0356105a0d451c95d786e185667e814a3ef501390b94aaeb4fe3` |
| c-unit-test | .osh/sessions/d21cb0a7f8ab/c-unit-test.json | `f6cbf61d1e84d56fbfa8e99a662b6c8d943196b21ef547d31acb41b41db7817e` |
| claude-review | .osh/sessions/d21cb0a7f8ab/claude-review.json | `40170f5d534a9b6a049e4f5729d8f545b73cf36fbe42f9e95dab91028d6bccc7` |
| code-review | .osh/sessions/d21cb0a7f8ab/code-review-unified.json | `56bab732f2f9cb855bf1605a6c504d24dc636c0cb7a34f4163c9737faa5e854c` |
| codegen-deploy | .yuleosh/reports/codegen-deploy.json | `0251331603a94476ab84dc304f2930841e5b3f2eb8c6297a16760223d69ef074` |
| coverage-review | .osh/sessions/d21cb0a7f8ab/coverage-review.json | `c7c54953f445436bfeb8340e067da0e079fde14442a4fa0b14a9e732a113cba5` |
| development | .osh/sessions/d21cb0a7f8ab/development-plan.md | `de958b35fd33a1ae6e6e5a986543531fad34bfd67cfbe78a50c3a95f4562f63a` |
| development-review | .osh/sessions/d21cb0a7f8ab/development-review.json | `d1b21699076e8ce4c703f950ee4a74a0224ee9d44eeb986e69260bd5ddebef45` |
| fault-injection | .osh/sessions/d21cb0a7f8ab/fault-injection-report.md | `f2ac4e569e76c4d2308e3964572ea17801d30468ec6f69e850d1e60f3240b156` |
| hwe1-requirements | docs/hw-requirements.md | `2f38d792bdd47ebfe7cd7eca46c098274393c704c473c5843c973d4b5dde9667` |
| hwe2-design | docs/hw-design.md | `64b68d1ab42664e5dbe42ad8e09118e1cd85893ea84f84c62e01836c8f76881c` |
| hwe3-implementation | docs/hw-implementation-report.md | `fd8a91797ec050c2ddfa601e8c265f5adf2d9176b0d9a9a67649dfa64586ddc3` |
| hwe4-review | docs/hw-verification-report.md | `d4557628b51053d196fe98adbb0e42204198535bb4201e70c55634b512e5a742` |
| integration-test | .osh/sessions/d21cb0a7f8ab/integration-test.json | `ac3acbb53d406cb3cdabe501102f0b47a046815af9a6111ea2ca0942da7c7037` |
| internal-code-review | .osh/sessions/d21cb0a7f8ab/internal-code-review.json | `b5f9090579f0940c2bac1fbbaa43866add7c0389f6f2b25a8f6fc3602392dac6` |
| man1-charter | docs/project-charter.md | `9a38aab716b1c5219a166891be8da3d0c78d810fa06bdb4e3b2f48a8b5196a5a` |
| man2-requirements | docs/requirements-baseline.md | `74456ab19dc338cbf9761c9c347f6ed9f4fc53fb2cf2730d73acba81dd415c4e` |
| man3-project | docs/project-plan.md | `98e03996e270fd129b66a37fb359c3552a931f1cc8d302a9f5c395e860fa27b7` |
| man4-quality | docs/quality-management.md | `a721307c4ce1923f641a86a24b49d514f06e2e86df1e1cce09ec058c3b0629a6` |
| measurement | docs/measurement-report.md | `09802a3b3da9a1586ad3afd73f841c2dbf565f88f8e33d28bea5d194e85f8e3b` |
| merge-gate | .osh/sessions/d21cb0a7f8ab/merge-gate-report.json | `8cc40f2e00aa976f259c23d3979c0ba8de1abc8b4c3eb326223205a0e9308c16` |
| misra-review | .osh/sessions/d21cb0a7f8ab/misra-review.json | `b12ae32b3ad9c8eca04c69c854d5b9b5affaccebba8403a7e77ee842a7ff0913` |
| mle1-requirements | docs/ml-requirements.md | `aa68b2cc34a1cc33b750133e93f3667e4c43e56f54f95b5b2f5a39502e72ec0d` |
| mle2-approach | docs/ml-approach.md | `c63f757c551fa120d99508048469d65a0ad8aee9a7a34826fd97d5ff9b031282` |
| mle3-review | docs/ml-training-report.md | `ac6c5ed2cb24584cb84fbe5211ebde2c3baa000cb0c30545dbb90b2c406de6de` |
| mle4-evaluation | docs/ml-evaluation-report.md | `9f807ae0b4f4da6ea9b11f519d62b3285d4ad9dbe2d4736134258891c7a2e412` |
| pim1-establishment | docs/process-definition.md | `228a828d333c890f5f73820c21cff5e71c108502ffc8080d8a29c3b1437e4951` |
| pim2-assessment | docs/process-assessment.md | `c7591932f7f1c4983947feca3dfde95cb86667a8059368afbe2a4bd0afb59bd1` |
| pim3-improvement | docs/process-improvement-report.md | `7f786cd0f15e5cb53b9dae51499261a6fe039d0bfc4034bd795156bfc40a0bcd` |
| prd | .osh/sessions/d21cb0a7f8ab/prd.md | `eec9fe0a361e20843d81acec5effee98d6893be1f61bd3ada4778f583e38d62a` |
| prd-review | .osh/sessions/d21cb0a7f8ab/prd-review.json | `d7abd9bb26e4df63331f735d2214c3ddaab3665abe80c9555a6cb65400e55c59` |
| qemu-verify | .osh/sessions/d21cb0a7f8ab/qemu-verify.json | `4e6588e5314783959fd856767f57bddaa086f40cec586496bc26dec691e3f200` |
| reu1-assets | docs/reuse-asset-library.md | `1b1ab7c605d198920148a206535441088961872f9a5e574c954b029d472285ad` |
| reu2-reuse | docs/reuse-report.md | `8c27ca9447933ca0ec4b0f301d06434ad30305da05041bbc54d53a90c23c3080` |
| review-critical-safety | .osh/sessions/d21cb0a7f8ab/critical-safety-report.json | `43f75898acf8268bc90d69c30d8b5bca7c6c240e6313d6d74610b815ad537e3a` |
| risk-assessment | docs/risk-report.md | `e0056b53085dc6539c6692c84acf9866e4a08f8f42adb9c55f52b31e539e1ad5` |
| self-test | .osh/sessions/d21cb0a7f8ab/self-test-report.md | `bc8448a65d33428c4df0dcb92a16753d6893f1947e03c1dc8be9fc17f530db3e` |
| spec-check | .osh/sessions/d21cb0a7f8ab/spec-check.json | `6168a537dbe4e5d5ec1a6650156a9b97cc03146aeb258887d85fcd7209959dbc` |
| spl1-review | docs/tender-plan.md | `108069b4ae2b8fa2e7ca3a4a4b1cf7da24e99b60f62965e5c2c38e2b3c821877` |
| sup1-quality | docs/qa-plan.md | `f5445f712d5f48ddc2e50ce031694bb11a089baa44e55e622a490d782f08d46e` |
| sup10-change | docs/change-requests.md | `4219e1dfef04e7b4253ad689445e06378585b1ec1cd85f536b9c677eaf93f34f` |
| sup2-review | docs/verification-plan.md | `010fae236e50055fd134bfee034f6264521b7dcdeff9bdd372476c4c93babe2b` |
| sup3-review | docs/product-validation.md | `86b49213bcdee9f803872c10381d13d325013e288402b27eaea6f13250aaa877` |
| sup4-joint-review | docs/joint-review-report.md | `0a900879fb00559343928e4a88cb1739fb2bf731ff32d3e581980ffa8cf7bac9` |
| sup5-audit | docs/audit-report.md | `7d5e09da64660895c9f3e0f39859a2d725dd3a5f724679cc6b2b2a59ae4c7639` |
| sup6-evaluation | docs/product-evaluation.md | `c060d5054c501770fa01b94592fbc681a5b089da4625a233751e673ecc80e8d3` |
| sup7-documentation | docs/documentation-plan.md | `263a150ea9381618d3efc493e2f40d1fd4877976222719bbf1f33971e47ffa48` |
| sup8-config | docs/configuration-management.md | `de07dedf9f8da5cb91af05d7c7afbaf8f31717a9b38eed1d8f0796f222ef2eb0` |
| sup9-problem | docs/known-issues.md | `3e25dad36c8b93531d3236ed711103a7977873c8a0be1d05c44801ad7283d148` |
| super-analysis | .osh/sessions/d21cb0a7f8ab/startup-analysis.md | `284ec08e2b1e9501cd5688ce06112e164e1360a8bd6d4692cd25001aa66b7eec` |
| sys-architecture | docs/system-architecture.md | `2eb0303dfc2804423b51d4faa840b521b46e7e03f52032b87d19f4748957f6b1` |
| sys-integration | docs/system-integration.md | `57424da28827a1845ce0ddd712d05afead62370bbb1b929acdd69c1581b7f85e` |
| sys-req-review | .osh/evidence/sys-review.json | `aa9420377a78dba77a054c7b88d96112d6d3020fa63fdccd494107e0035e27a0` |
| sys-requirements | docs/system-requirements.md | `46d99779a15e1705e09f836b5eaa1150e39e2bfdfc295d53ba0def204796dae1` |
| sys-validation | docs/system-validation.md | `d95331e243e32419644ce2a0ffe23742e1a85930aff6d3233504b77e7cd69e5d` |
| sys-verification | docs/system-verification.md | `9a31b0cd2c08ce97c29972f897485cf2e4f077667a9659ffb8788a2ae936d9e5` |
| sys_spec_alignment | .osh/sessions/d21cb0a7f8ab/sys-spec-alignment.json | `ec6cb0fe718f1d9353ade601d3bc5d1704cf396f7fcd5930013139a4b2c53a81` |
| test-case-gen | .osh/sessions/d21cb0a7f8ab/test-cases.json | `53ab6c6f8d563e09dee0a603212b36925f504b9bca05911524f4a6013f4f2362` |
| test-codegen | .osh/sessions/d21cb0a7f8ab/test-codegen.json | `c64df772900023e80f3211f805e7f172b62df9241a58da814d8bd7835d155322` |
| test-planning | .osh/sessions/d21cb0a7f8ab/test-plan.md | `e980631039d3045729ff9eeb40fdc7cb3e8f88e76c1dda434adddc5bf5dd2069` |
| test-qualification | .osh/sessions/d21cb0a7f8ab/qualification-test.json | `fc59ff47518b10c0655bd81f65b323364889b2c2254e59524191213b70935a7d` |
| val-review | docs/validation-report.md | `24d67dceef61ad303746109a275572e89b9db33341b3a01895f620d7613a673f` |
| verify-loop | .osh/sessions/d21cb0a7f8ab/verify-loop.json | `872a04fb3bd150231f94585aa214d089c72914a4d88af74e4b85717406e84f71` |

## 批准与归档

- 当前批准状态：待批准。
- 批准记录写入 `docs/release-manifest.yaml` 的 `approval_status` 字段。
- 发布包与清单一并归档，供后续审计复核。
