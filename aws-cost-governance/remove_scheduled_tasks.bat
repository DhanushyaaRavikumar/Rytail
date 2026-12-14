@echo off
schtasks /Delete /TN "AWS Cost Governance - 6h Alerts" /F
schtasks /Delete /TN "AWS Cost Governance - 12h Report" /F
pause
