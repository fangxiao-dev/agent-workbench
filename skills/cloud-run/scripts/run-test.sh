#!/usr/bin/env bash
# 在云端虚拟机里运行：执行任务命令，把结果推到独立的结果分支。
# 全部机械完成，模型只需要调用这一个脚本，也不会读到测试日志。
set -u

dir=$(dirname "$0")   # 调用方在仓库根目录用相对路径执行
cd "$(git rev-parse --show-toplevel)" || exit 1
# shellcheck disable=SC1091
. "$dir/task.env"   # CT_ID CT_SHA CT_TIMEOUT_MIN

log=$(mktemp)
out=$(mktemp)
start=$(date +%s)

# 从本会话的记录里读实际模型；不是 haiku 就不执行（读不到时照常执行，结果里记空）
model=$(grep -rhoE '"model": ?"claude-[^"]+"' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects" 2>/dev/null |
        grep -oE 'claude-[^"]+' | sort -u | paste -sd, -)

if [ -n "$model" ] && printf '%s\n' "${model//,/$'\n'}" | grep -qv haiku; then
  echo "云端模型是 $model，不是 haiku，未执行任务命令" >"$log"
  code=126
else
  timeout --kill-after=30 "${CT_TIMEOUT_MIN}m" bash "$dir/cmd.sh" >"$log" 2>&1 </dev/null
  code=$?
fi
elapsed=$(( $(date +%s) - start ))

case "$code" in
  0)       status=pass ;;
  124)     status=timeout ;;
  137)     # 被 SIGKILL：没到时限就是外部杀掉的，多半内存不足
           if [ "$elapsed" -lt $(( CT_TIMEOUT_MIN * 60 )) ]; then status=killed; else status=timeout; fi ;;
  126|127) status=error ;;     # 命令不存在或不可执行
  *)       status=fail ;;
esac

printf '{"id":"%s","sha":"%s","status":"%s","exit_code":%d,"duration_s":%d,"model":"%s"}\n' \
  "$CT_ID" "$CT_SHA" "$status" "$code" "$elapsed" "$model" >"$out"

# 用底层命令造一个只含两个文件的提交，不改动工作区
r=$(git hash-object -w "$out")
l=$(tail -c 2000000 "$log" | git hash-object -w --stdin)
tree=$(printf '100644 blob %s\tlog.txt\n100644 blob %s\tresult.json\n' "$l" "$r" | git mktree)
commit=$(GIT_AUTHOR_NAME=cloud-run GIT_AUTHOR_EMAIL=cloud-run@localhost \
         GIT_COMMITTER_NAME=cloud-run GIT_COMMITTER_EMAIL=cloud-run@localhost \
         git commit-tree "$tree" -m "result $CT_ID [skip ci]")

for attempt in 1 2 3; do
  if git push --quiet origin "$commit:refs/heads/claude/ct-result-$CT_ID"; then
    echo "CT $CT_ID status=$status exit=$code pushed"
    exit 0
  fi
  sleep $(( attempt * 5 ))
done
echo "CT $CT_ID status=$status exit=$code PUSH_FAILED"
exit 1
