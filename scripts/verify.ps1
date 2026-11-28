# verify.ps1 —— 本仓库的唯一"绿"标准（AUDIT 0.2 全局门禁）
# 每个提交前跑。违反"先红后绿 / 一次一包"时用此脚本复现门禁。
$ErrorActionPreference = "Stop"

Write-Host "=== [1/4] 单元测试（默认排除 live/integration）===" -ForegroundColor Cyan
python -m pytest tests/ -q

Write-Host "=== [2/4] CI 版（显式排除 live/integration）===" -ForegroundColor Cyan
python -m pytest tests/ -q -m "not live and not integration"

Write-Host "=== [3/4] 契约导出零漂移 ===" -ForegroundColor Cyan
python docs/generate_contract_schemas.py
git diff --exit-code docs/contracts

if (Test-Path frontend/node_modules) {
  Write-Host "=== [4/4] 前端 typecheck + build ===" -ForegroundColor Cyan
  Push-Location frontend
  npm run typecheck
  npm run build
  # E10 契约映射层验收：用后端 golden fixture 断言映射后无 undefined
  node --experimental-strip-types scripts/contract_map_check.ts
  Pop-Location
}

Write-Host "VERIFY OK" -ForegroundColor Green
