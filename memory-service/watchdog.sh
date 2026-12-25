#!/bin/bash
# 记忆服务看门狗：每分钟检查接口，不通则拉起
# 用法：crontab -e 加一行  * * * * * /opt/personal-agent/memory-service/watchdog.sh
LOG=${WATCHDOG_LOG:-/var/log/embed-watchdog.log}
SERVICE=${EMBED_SERVICE:-embed.service}
ts() { date '+%F %T'; }

# 1. 接口能响应就正常退出
curl -s --max-time 5 http://127.0.0.1:11435/ >/dev/null 2>&1 && exit 0

# 2. 服务没在运行 -> 立即拉起
if [ "$(systemctl is-active "$SERVICE" 2>/dev/null)" != "active" ]; then
  echo "$(ts) NOT_ACTIVE -> restart" >> "$LOG"
  systemctl restart "$SERVICE"
  exit 0
fi

# 3. 服务 active 但端口未监听：120 秒内视为模型加载中，超过则判定僵死
if ! ss -ltn 2>/dev/null | grep -q ':11435 '; then
  START_EPOCH=$(systemctl show "$SERVICE" -p ActiveEnterTimestamp --value | xargs -r date -d {} +%s 2>/dev/null)
  NOW=$(date +%s)
  if [ -n "$START_EPOCH" ]; then
    AGE=$((NOW - START_EPOCH))
    if [ "$AGE" -gt 120 ]; then
      echo "$(ts) ACTIVE_BUT_NO_LISTENER_${AGE}s -> restart" >> "$LOG"
      systemctl restart "$SERVICE"
    fi
  fi
fi