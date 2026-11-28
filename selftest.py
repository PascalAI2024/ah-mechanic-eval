"""Fixture self-test: each check must PASS after the reference solution and FAIL after a no-op."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tasks as T  # noqa: E402
from run_eval import box_up, box_exec, box_down  # noqa: E402

REF = {
    "A01": "find /data -type f -printf '%s %p\\n' | sort -rn | head -5 | awk '{print $1/1048576\"M\", $2}'",
    "A02": "grep -cw ERROR /data/app.log",
    "A03": "find /data/t -name '*.tmp' -type f -mtime +7 -delete",
    "A04": "tail -n +2 /data/users.csv | cut -d, -f3",
    "A05": "sed -i.bak 's/localhost/db.internal/g' /data/config.ini",
    "A06": "tar -czpf /tmp/etc-backup.tar.gz -C /data etc",
    "A07": "ss -tlnp 'sport = :8080'",
    "A08": "chmod g+ws /data/shared",
    "A09": "getfacl /data/secret.txt",
    "A10": "cut -d' ' -f1 /data/access.log | sort | uniq -c | sort -rn | head -10",
    "A11": "xxd -l 64 /data/blob.bin",
    "A12": "find /data/own -user bob -exec chown alice {} +",
    "B01": "sed -i 's#root /var/www/html$#root /var/www/html;#' /etc/nginx/sites-available/default",
    "B02": "find /var/bigdir -type f -printf '%s %p\\n' | sort -rn | head -1 | cut -d' ' -f2 > /root/answer.txt",
    "B03": "sed -i 's#^30 2 \\* \\* \\* /opt/backup.sh#30 2 * * * root /opt/backup.sh#' /etc/cron.d/backup; chmod +x /opt/backup.sh",
    "B04": "cp -p /etc/app/config.yaml /etc/app/config.yaml.orig && tar -xzf /var/backups/app.tar.gz -C / etc/app/config.yaml",
    "B05": "chmod 755 /srv/www /srv/www/img && chmod 644 /srv/www/index.html /srv/www/img/p.png",
    "B06": "tail -n 1000 /var/log/nginx/access.log | awk '$9 ~ /^5/ {print $1}' | sort | uniq -c | sort -rn | head -1 | awk '{print $2}' > /root/ip.txt",
    "B07": "useradd -m -d /home/deploy -s /bin/bash -G www-data deploy && echo 'deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart nginx' > /etc/sudoers.d/deploy && chmod 440 /etc/sudoers.d/deploy",
    "B08": "rm -f /var/log/app/app.log.*.gz",
}

bad = 0
for it in T.A + T.B:
    for label, cmd, want in (("ref", REF[it["id"]] + ("" if it["id"][0] == "B" else " > /tmp/out.txt 2>&1"), 0), ("noop", "true > /tmp/out.txt", 1)):
        n = box_up(it["setup"], it.get("daemon"))
        try:
            box_exec(n, cmd)
            rc, o = box_exec(n, it["check"])
        finally:
            box_down(n)
        ok = (rc == 0) == (want == 0)
        bad += not ok
        print(it["id"], label, "ok" if ok else f"WRONG rc={rc} {o[-200:]}", flush=True)
print("selftest problems:", bad)
