# Flatten auditd execve events: one line per exec with login account, session, exe and argv.
# Usage: awk -f audit_exec.awk audit.log.4 audit.log.3 ... audit.log   (oldest first)
# Output (tab-separated): epoch  auid  account  ses  uid  exe  argv
#
# LIMITS (read before running; the template's agents must):
# `awk -f tools/audit_exec.awk audit.log.N ... audit.log` (oldest first). Output TSV: epoch,
# auid, account, ses, uid, exe, argv.
# - Only `syscall=59` (x86_64 `execve`). 32-bit compat `execve`, `execveat`, and other
#   architectures (arm64 is 221) are not captured.
# - The account name comes from `USER_START`/`USER_LOGIN` records seen earlier in the
#   input; without them it prints `?`. Pass all files, oldest first.
# - Arguments long enough for auditd to split (`a0_len=` / `a0[0]=`) come out empty;
#   argv is cut at 40 arguments and 300 characters.
# - An event is printed only when its `PROCTITLE` or `EOE` record arrives; a log cut
#   mid-event loses that event.
function hexdecode(s,    out, i, c) {
    if (s !~ /^[0-9A-F]+$/ || length(s) % 2) return s
    out = ""
    for (i = 1; i <= length(s); i += 2) {
        c = (index("0123456789ABCDEF", substr(s, i, 1)) - 1) * 16 + index("0123456789ABCDEF", substr(s, i + 1, 1)) - 1
        out = out (c == 0 ? " " : sprintf("%c", c))
    }
    return out
}
function field(line, key,    m) {
    if (match(line, " " key "=[^ ]+")) {
        m = substr(line, RSTART + length(key) + 2, RLENGTH - length(key) - 2)
        gsub(/^"|"$/, "", m)
        return m
    }
    return ""
}
{
    if (!match($0, /msg=audit\([0-9]+\.[0-9]+:[0-9]+\)/)) next
    stamp = substr($0, RSTART + 10, RLENGTH - 11)
    split(stamp, p, ":"); id = p[2]; t = int(p[1])
}
/^type=(USER_START|USER_LOGIN) / {
    a = field($0, "auid"); acct = field($0, "acct")
    if (a != "" && acct != "" && a != "4294967295") name[a] = hexdecode(acct)
    next
}
/^type=SYSCALL / && / syscall=59 / {
    sc_t[id] = t; sc_auid[id] = field($0, "auid"); sc_ses[id] = field($0, "ses")
    sc_uid[id] = field($0, "uid"); sc_exe[id] = field($0, "exe")
    next
}
/^type=EXECVE / {
    n = field($0, "argc") + 0; argv = ""
    for (i = 0; i < n && i < 40; i++) argv = argv (i ? " " : "") hexdecode(field($0, "a" i))
    ev_argv[id] = argv
    next
}
/^type=PROCTITLE / || /^type=EOE / {
    if ((id in sc_t) && (id in ev_argv)) {
        a = sc_auid[id]
        printf "%d\t%s\t%s\t%s\t%s\t%s\t%s\n", sc_t[id], a, (a in name ? name[a] : "?"), sc_ses[id], sc_uid[id], sc_exe[id], substr(ev_argv[id], 1, 300)
        delete sc_t[id]; delete ev_argv[id]
    }
}
