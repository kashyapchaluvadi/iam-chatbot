@echo off
cd /d C:\iam-chatbot
venv\Scripts\python.exe send_report.py >> report_log.txt 2>&1
