# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Shared pure-stdlib POSIX shell probe snippets for macOS/Darwin hosts."""

from __future__ import annotations

MACOS_DAEMON_ACTIVE_SH = (
    "(command -v launchctl >/dev/null 2>&1 "
    "&& launchctl list 2>/dev/null | "
    "awk '$1 ~ /^[0-9]+$/ && $3 ~ /(agy-remote-control|antigravity-cli-daemon)/ {found=1} END{exit !found}')"
)

MACOS_LS_COUNT_SH = (
    "LS_VAL=$(pgrep -fc '[l]anguage_server' 2>/dev/null); "
    "[ -z \"$LS_VAL\" ] && LS_VAL=$(pgrep -af '[l]anguage_server' 2>/dev/null | wc -l | tr -d ' ')"
)


def build_macos_ram_probe_sh(*, format_human: bool = False, fallback_unknown: bool = False) -> str:
    """Build a POSIX-sh macOS memory probe snippet using `sysctl -n hw.memsize` + `vm_stat`."""
    if format_human:
        end_body = (
            'END{if(tot+0>0) printf "Mem: %d MB used / %d MB total\\n", '
            "int(((a+w+c)*ps)/1048576), int(tot/1048576)}"
        )
    elif fallback_unknown:
        end_body = (
            "END{if(tot+0>0){u=int(((a+w+c)*ps)/1048576); t=int(tot/1048576); "
            'print "MEM="u"/"t} else print "MEM=unknown"}'
        )
    else:
        end_body = 'END{if(tot+0>0){print "MEM="int(((a+w+c)*ps)/1048576)"/"int(tot/1048576)}}'
    return (
        '_tot=$(sysctl -n hw.memsize 2>/dev/null) && '
        'vm_stat 2>/dev/null | awk -v tot="$_tot" '
        "'NR==1{match($0,/[0-9]+/); ps=(RLENGTH>0)?substr($0,RSTART,RLENGTH)+0:4096} "
        "/^Pages active:/{a=$NF+0} /^Pages wired down:/{w=$NF+0} /^Pages occupied by compressor:/{c=$NF+0} "
        f"{end_body}'"
    )


__all__ = [
    "MACOS_DAEMON_ACTIVE_SH",
    "MACOS_LS_COUNT_SH",
    "build_macos_ram_probe_sh",
]
