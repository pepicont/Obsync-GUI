"""`obsync` command line. The systemd units, the app and the extension call it."""

import argparse
import json
import sys

from . import VERSION, actions, config, rclone, state, systemd


def _cmd_init(args) -> int:
    if config.paths.config_file().exists() and not args.force:
        print("config already exists (use --force to replace it)", file=sys.stderr)
        return actions.EXIT_REFUSED
    vault = config.new_vault(args.local, args.remote, args.name,
                             sync_obsidian=not args.no_obsidian)
    config.save(config.new_config(vault))
    config.ensure_filters(vault)
    print(config.paths.config_file())
    return actions.EXIT_OK


def _record_modes() -> None:
    state.update(auto_sync=systemd.auto_sync_enabled(), sync_on_change=systemd.watch_enabled())


def _cmd_auto(args, is_enabled, set_enabled) -> int:
    """`auto` (timer) and `on-change` (watcher); each one turns the other off."""
    if args.value == "status":
        print("on" if is_enabled() else "off")
        _record_modes()
        return actions.EXIT_OK
    ok = set_enabled(args.value == "on")
    _record_modes()
    return actions.EXIT_OK if ok else actions.EXIT_FAILED


def _cmd_watch() -> int:
    from . import watch
    try:
        return watch.watch()
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return actions.EXIT_NO_CONFIG


def _cmd_interval(args) -> int:
    cfg = config.load()
    cfg["interval_min"] = args.minutes
    config.save(cfg)
    systemd.write_interval(args.minutes)
    state.update(intervalo_min=args.minutes)
    return actions.EXIT_OK


def _cmd_icon(args) -> int:
    cfg = config.load()
    if args.value == "status":
        print("on" if cfg.get("show_icon", True) else "off")
    else:
        cfg["show_icon"] = args.value == "on"
        config.save(cfg)
    return actions.EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="obsync", description="Obsync-GUI sync service")
    p.add_argument("--version", action="version", version=f"obsync {VERSION}")
    p.add_argument("--vault", help="vault id (default: the active one)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sync", help="two-way sync (rclone bisync)")
    s.add_argument("--confirm-deletes", action="store_true",
                   help="run once with --max-delete 100 after the user confirmed")
    sub.add_parser("confirm-deletes", help="same as sync --confirm-deletes")
    sub.add_parser("cancel-deletes", help="discard a pending mass delete")
    sub.add_parser("check", help="compare local and remote, change nothing")
    sub.add_parser("repair-preview", help="backup + resync dry run")
    sub.add_parser("repair", help="real resync (needs a fresh repair-preview)")
    sub.add_parser("status", help="print state.json")
    sub.add_parser("clear-log", help="empty the activity history and the log files")

    a = sub.add_parser("auto", help="automatic sync timer")
    a.add_argument("value", choices=("on", "off", "status"))
    oc = sub.add_parser("on-change", help="sync only after the vault changes (turns auto off)")
    oc.add_argument("value", choices=("on", "off", "status"))
    sub.add_parser("watch", help="watch the vault and sync after changes (used by systemd)")
    ic = sub.add_parser("icon", help="show or hide the GNOME top bar icon")
    ic.add_argument("value", choices=("on", "off", "status"))
    i = sub.add_parser("interval", help="minutes between automatic syncs")
    i.add_argument("minutes", type=int, choices=config.INTERVALS)

    st = sub.add_parser("start", help="run an action through systemd (non blocking)")
    st.add_argument("action", choices=systemd.ACTIONS)

    n = sub.add_parser("init", help="create the configuration")
    n.add_argument("--local", required=True, help="local vault folder")
    n.add_argument("--remote", required=True, help="rclone remote, e.g. remote:Folder")
    n.add_argument("--name")
    n.add_argument("--no-obsidian", action="store_true", help="do not sync .obsidian")
    n.add_argument("--force", action="store_true")
    sub.add_parser("remotes", help="list rclone remotes")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "sync":
            return actions.sync(args.vault, confirm_deletes=args.confirm_deletes)
        if args.command == "confirm-deletes":
            return actions.sync(args.vault, confirm_deletes=True)
        if args.command == "cancel-deletes":
            return actions.cancel_deletes()
        if args.command == "check":
            return actions.check(args.vault)
        if args.command == "repair-preview":
            return actions.repair_preview(args.vault)
        if args.command == "repair":
            return actions.repair(args.vault)
        if args.command == "status":
            print(json.dumps(state.read(), indent=2, ensure_ascii=False))
            return actions.EXIT_OK
        if args.command == "clear-log":
            return actions.clear_log()
        if args.command == "auto":
            return _cmd_auto(args, systemd.auto_sync_enabled, systemd.set_auto_sync)
        if args.command == "on-change":
            return _cmd_auto(args, systemd.watch_enabled, systemd.set_watch)
        if args.command == "watch":
            return _cmd_watch()
        if args.command == "icon":
            return _cmd_icon(args)
        if args.command == "interval":
            return _cmd_interval(args)
        if args.command == "start":
            return actions.EXIT_OK if systemd.start(args.action) else actions.EXIT_FAILED
        if args.command == "init":
            return _cmd_init(args)
        if args.command == "remotes":
            print("\n".join(rclone.list_remotes()))
            return actions.EXIT_OK
    except actions.Busy:
        print("another obsync run is in progress", file=sys.stderr)
        return actions.EXIT_BUSY
    except actions.Refused as exc:
        print(f"refused ({exc.code}): {exc}", file=sys.stderr)
        return actions.EXIT_REFUSED
    except config.ConfigMissing as exc:
        print(f"no configuration yet: {exc}", file=sys.stderr)
        return actions.EXIT_NO_CONFIG
    except config.ConfigError as exc:
        print(f"invalid configuration: {exc}", file=sys.stderr)
        return actions.EXIT_NO_CONFIG
    except rclone.RcloneMissing:
        print("rclone is not installed", file=sys.stderr)
        state.update(estado="error", ultimo_error={"codigo": "sin_rclone",
                                                   "mensaje": "rclone is not installed",
                                                   "fecha": state.now_iso()})
        return actions.EXIT_FAILED
    return actions.EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
