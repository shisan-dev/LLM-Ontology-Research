#!/bin/zsh
cd "$(dirname "$0")/.." || exit 1
conda run --no-capture-output -n ontology-llm python api-ontology/run.py
printf '\n按回车关闭窗口。'
read
