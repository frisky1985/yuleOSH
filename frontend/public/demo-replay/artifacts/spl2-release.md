# 发布计划（SPL.2）

## 发布范围

- 发布版本：`unversioned`。
- 发布会话：`run-20261207-090114`。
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
| acq1-preparation | docs/acquisition-plan.md | `23b8e93e299fbe215528169c0a8f65be6c9a13727a935357283cda7312acdfec` |
| acq2-review | docs/supplier-selection.md | `489ceaaac0e347c404de9b0345b08e5c54f3b1135240d2ae6764bbca057198e9` |
| acq3-contract | docs/contract-agreement.md | `d0fc9f80409bc79aa0096397a10bd6bc8dab9fcd19ab0ddf530948d6d2a61f2b` |
| acq4-monitoring | docs/supplier-monitoring-report.md | `6dd7c895f05a99093d0547d9e599952ea12fc7d2dc29380e9787359bd60c54b9` |
| arch-review | .osh/sessions/2cbf9ac46fcc/arch-review.json | `72d3706479e0939ba3f0c277d673815bcc6da7201a6d0b80c693218a7b6d1e52` |
| architecture | .osh/sessions/2cbf9ac46fcc/architecture.md | `f47fd1e56c6224d856d42871bc9b7c5029069b63cc7b797c32dcc57d14868e19` |
| c-unit-test | .osh/sessions/2cbf9ac46fcc/c-unit-test.json | `80bb6ef83e51c571154771c6693706673b982c179fabd8fd6073193e730142df` |
| claude-review | .osh/sessions/2cbf9ac46fcc/claude-review.json | `2db6ef59f7342cc8ba164cc86140f2e293e738cabb27cdf24849637e3c2309b1` |
| code-review | .osh/sessions/2cbf9ac46fcc/code-review-unified.json | `56a9ee06b233b4e870f5fa16bc4fedc8819f44d73225cee69540a9333f33e89d` |
| codegen-deploy | .yuleosh/reports/codegen-deploy.json | `0251331603a94476ab84dc304f2930841e5b3f2eb8c6297a16760223d69ef074` |
| coverage-review | .osh/sessions/2cbf9ac46fcc/coverage-review.json | `9812c89faff14447da258e7cf7e0d2397f7b4242ede142844808365b9ba15cc2` |
| development | .osh/sessions/2cbf9ac46fcc/development-plan.md | `b2182e8d32bc2925cb7d4e5be280b39b022ea9e62ed832e57193019e754efd37` |
| development-review | .osh/sessions/2cbf9ac46fcc/development-review.json | `adc8311cc86033dfa604862027c6173cc7fb4ee0871f2588b09788a24435d41e` |
| fault-injection | .osh/sessions/2cbf9ac46fcc/fault-injection-report.md | `3f2913a083db0942794f01d259407a9bcece3261cc2686a5e170a4b6c9c727bb` |
| hwe1-requirements | docs/hw-requirements.md | `d1c04d8e3e19020dfec3002e682d7de9fba835302f63f0dab277e7996df1ed99` |
| hwe2-design | docs/hw-design.md | `b738fc44ff2a3a3e8c682326f1ba7763f71d3e6de8db5593a24f5dd09939368e` |
| hwe3-implementation | docs/hw-implementation-report.md | `f216131052b61246ca4c79f04a4e77e5f35b7ae42d8de555a46f3aa188cc1149` |
| hwe4-review | docs/hw-verification-report.md | `f79ba6d4f8061011f85ccf4a2c6965ae9382d7e52455715b1929b6a3fe4504c6` |
| integration-test | .osh/sessions/2cbf9ac46fcc/integration-test.json | `7c58dd3cf3bb47dfeaf1ab099198ba377c30626013b7d345e4ad790dda80f6b2` |
| internal-code-review | .osh/sessions/2cbf9ac46fcc/internal-code-review.json | `7e82e9815ee5a5f7433588f926d19f75441aa78a31d0f8afa1e7d56976eedf02` |
| man1-charter | docs/project-charter.md | `e4867d2b89a18ab9879efb8f6a711d030e1fe0f79a388fd4169959c8ee846a23` |
| man2-requirements | docs/requirements-baseline.md | `25e0779680ad3eac31501cd84547a93d4e38b3b8b82568d8a6e177cb9329a422` |
| man3-project | docs/project-plan.md | `db9cbf73fd2a9e81694d608c2a0faa38f38e22d72658b2eb52f425f444c3b0bd` |
| man4-quality | docs/quality-management.md | `6f4bc7843aff865672d237080db8d21f905ea970e4b2dedf64542bb0d9b53243` |
| measurement | docs/measurement-report.md | `59bae15e2ca47e4bc838c0ccec81c4dbea1d7f925ca29bddcbfbde8d2f3f0a38` |
| merge-gate | .osh/sessions/2cbf9ac46fcc/merge-gate-report.json | `8cc40f2e00aa976f259c23d3979c0ba8de1abc8b4c3eb326223205a0e9308c16` |
| misra-review | .osh/sessions/2cbf9ac46fcc/misra-review.json | `46b1ae5335b40eed92d4429e74ad84f8e8396522ab272587c739280c76708908` |
| mle1-requirements | docs/ml-requirements.md | `037b1aefab9e936ede6585a4bd55827d6d5d45e12e3bc3f19ea4c98bee3c2514` |
| mle2-approach | docs/ml-approach.md | `ac00f9f477798ce60f7c84ea68078a17839e45ebff998e95afaf5f461164d98b` |
| mle3-review | docs/ml-training-report.md | `57558e0e8d21a02a73a188ce8c41a7b6f8914739a1ea1e84df6f4f0c7b141593` |
| mle4-evaluation | docs/ml-evaluation-report.md | `2de36d69737708de2c481e170906f3ecfcdecdad58a94966cc0515aa5c18a73a` |
| pim1-establishment | docs/process-definition.md | `c6bc533e854d9291fd9a7a78e84e0ce1cda9eddd50c69e8a1147e514044ecdec` |
| pim2-assessment | docs/process-assessment.md | `487ac1f5de416cfe2d28537447495a087be9647df7ea4532ca95254f99e39573` |
| pim3-improvement | docs/process-improvement-report.md | `bf43f3fa50c877ef42f40d422840db33cb456af90a7bbbb05b6f39fec999f2c5` |
| prd | .osh/sessions/2cbf9ac46fcc/prd.md | `d00dd4f383aa5fd27c05ad7460238a5ab46c51073574ba6bc6ecf279baf3f7dd` |
| prd-review | .osh/sessions/2cbf9ac46fcc/prd-review.json | `27e6e355958ef2579b66fedeb4ec372016e0853e871a441dd5d515b7a3552a27` |
| qemu-verify | .osh/sessions/2cbf9ac46fcc/qemu-verify.json | `00c2457346aa0ba7d417e80dff41e19d4710a67b58e9ce1f1c21aefbf0960489` |
| reu1-assets | docs/reuse-asset-library.md | `25b0e668cfe92b00f7dcdea353d53cd81646d61308d323d80ab73d4cb34ae5e1` |
| reu2-reuse | docs/reuse-report.md | `aa7c8e083e9c7dbb2e78acae76f1f42ca146cc27d9dd312e390b19f37b02d56f` |
| review-critical-safety | .osh/sessions/2cbf9ac46fcc/critical-safety-report.json | `26a64da7b2955c250579fe9f4bd1ed6ed2ef35cfa3a4feeadd3077a9bf70f68e` |
| risk-assessment | docs/risk-report.md | `2bb1305f43511fb6c95c625fab609d8e16cb653fbd240b46d95d554ecb878c8d` |
| self-test | .osh/sessions/2cbf9ac46fcc/self-test-report.md | `ab2a9a5ffa10af7cabe048de74346fb79c3cfac62e832e93eed84d422c7bb1c2` |
| spec-check | .osh/sessions/2cbf9ac46fcc/spec-check.json | `ec32b7d6bfe4f0c902f95bf2bafbf4912c9e43697255583ed526993d481ee56a` |
| spl1-review | docs/tender-plan.md | `625cf02e0697cb4bc5d460e41adf3a06ec1571b4971f5ee4a5f431321734fd5a` |
| sup1-quality | docs/qa-plan.md | `3d79400b6ab71efe17487d091a61dfe15d81fd8f89c5efc78f432852e4187d24` |
| sup10-change | docs/change-requests.md | `82ac612c83fa9f4f4d60ac37a8937d825e540797e71decd691f1abbfeb3c52af` |
| sup2-review | docs/verification-plan.md | `2f65f7564fabe5c2a3f99b29d6c66882db34c0c38e909784c9e1a04484314b90` |
| sup3-review | docs/product-validation.md | `d7334864f0580613aa3ed7694381b939fa5cbb1b3aee34fd92f23b29a219f360` |
| sup4-joint-review | docs/joint-review-report.md | `e76fe083f878a5b1a65864af2261ec4c03b1c72f8b22109e03413f1da22cf22e` |
| sup5-audit | docs/audit-report.md | `6e1443e9cb5ab24ff37e4fc00b771e0065f6f455579e9e995393b25caf404cee` |
| sup6-evaluation | docs/product-evaluation.md | `873f7fa5675b1643970615547c41e1565ff470fa6d3f86f145a7131f39991722` |
| sup7-documentation | docs/documentation-plan.md | `eaf82a95f2b3efd202ec7dfffef2cbf2ebb3e3ed0092f64cf5b1daa41f550618` |
| sup8-config | docs/configuration-management.md | `08f85cd20cf13985181fb3232fe8556b1eaf7903f72b8859d62d0bf0a9ddd1d1` |
| sup9-problem | docs/known-issues.md | `a79cd35ea6b3034ee79ae08333489debc0b617767d68c5bbaaff33e5c1389a09` |
| super-analysis | .osh/sessions/2cbf9ac46fcc/startup-analysis.md | `800c242d6d527dc6f2b3a8814f149f6883490f304e4fdc64a68bcfb805a47fec` |
| sys-architecture | docs/system-architecture.md | `2eb0303dfc2804423b51d4faa840b521b46e7e03f52032b87d19f4748957f6b1` |
| sys-integration | docs/system-integration.md | `57424da28827a1845ce0ddd712d05afead62370bbb1b929acdd69c1581b7f85e` |
| sys-req-review | .osh/evidence/sys-review.json | `aa9420377a78dba77a054c7b88d96112d6d3020fa63fdccd494107e0035e27a0` |
| sys-requirements | docs/system-requirements.md | `46d99779a15e1705e09f836b5eaa1150e39e2bfdfc295d53ba0def204796dae1` |
| sys-validation | docs/system-validation.md | `d95331e243e32419644ce2a0ffe23742e1a85930aff6d3233504b77e7cd69e5d` |
| sys-verification | docs/system-verification.md | `9a31b0cd2c08ce97c29972f897485cf2e4f077667a9659ffb8788a2ae936d9e5` |
| sys_spec_alignment | .osh/sessions/2cbf9ac46fcc/sys-spec-alignment.json | `ec6cb0fe718f1d9353ade601d3bc5d1704cf396f7fcd5930013139a4b2c53a81` |
| test-case-gen | .osh/sessions/2cbf9ac46fcc/test-cases.json | `7f250a3dcea22d72e9b5eb910ff1af46c70fcee892f5945a0296c9a0900eb456` |
| test-codegen | .osh/sessions/2cbf9ac46fcc/test-codegen.json | `c631305a95e7086238916ad7b4891426c98d4f9d42823bb5e11bbe159ae1d847` |
| test-planning | .osh/sessions/2cbf9ac46fcc/test-plan.md | `625593ab79308409c47c60a6ab12e9161c288268731836f026d4ab54f8767e1e` |
| test-qualification | .osh/sessions/2cbf9ac46fcc/qualification-test.json | `e40f6941f8090bc0a76a604e60890709a6d078874c091878147d8fd267cbc1d1` |
| val-review | docs/validation-report.md | `24d67dceef61ad303746109a275572e89b9db33341b3a01895f620d7613a673f` |
| verify-loop | .osh/sessions/2cbf9ac46fcc/verify-loop.json | `333b63009a3e3edb2015cd8d71c7297e8f4acee7087e8de871b3ebb84633104a` |

## 批准与归档

- 当前批准状态：待批准。
- 批准记录写入 `docs/release-manifest.yaml` 的 `approval_status` 字段。
- 发布包与清单一并归档，供后续审计复核。
