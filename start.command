#!/bin/zsh
set -e
cd "${0:A:h}"

if [[ ! -x ./.venv/bin/python ]]; then
  print "未找到项目 Python 环境。请先在终端执行："
  print "  python3 -m venv .venv"
  print "  ./.venv/bin/pip install -r requirements.txt"
  print ""
  read "?按回车键关闭窗口..."
  exit 1
fi

exec ./.venv/bin/python app.py
