"""Command-line entry point used by Windows Task Scheduler.

    python run_monitor.py alerts        # 6-hour job: fetch, detect, e-mail new alerts
    python run_monitor.py report        # 12-hour job: consolidated management report
    python run_monitor.py collect       # fetch only (last refresh_days days)
    python run_monitor.py backfill      # fetch backfill_days of history (first live run)
    python run_monitor.py test-aws      # PASS/FAIL check of credentials and every IAM permission (read-only)
    python run_monitor.py test-email    # send a test e-mail
    python run_monitor.py set-mode live # switch config.json to live (or demo); edits only "mode"

Options: --profile NAME overrides aws.profile for this run (e.g. --profile costgov).
Exit codes: 0 ok, 1 failed, 2 not runnable (demo mode / invalid config).
Credentials are never printed or stored: they are read by boto3 from the AWS credential chain.
"""
import argparse
import json
import sys

from costgov import db, emailer
from costgov.aws_client import AwsError, CostExplorerClient, make_session
from costgov.collector import collect
from costgov import config as cfgmod
from costgov.config import ConfigError, db_path, load_config, set_mode, validate_config
from costgov.monitor import effective_config, run_alerts, run_report, setup_logging


def format_checks(result: dict, profile: str) -> str:
    lines = [f"AWS connection test – profile '{profile or '(default chain)'}', read-only calls, "
             "Cost Explorer/Budgets in us-east-1", ""]
    width = max([len(c["check"]) for c in result["checks"]] + [10])
    for c in result["checks"]:
        lines.append(f"{c['status']:<5} {c['check']:<{width}}  {c['detail']}")
    passed = sum(c["status"] == "PASS" for c in result["checks"])
    lines += ["", f"Summary: {passed}/{len(result['checks'])} checks passed."]
    if not result["checks"] or result["checks"][0]["status"] == "FAIL":
        lines.append("Credentials could not be used – nothing else was tested.")
    lines.append("Cost: each Cost Explorer request is billed $0.01 (this test makes about 5-7).")
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="AWS Cost Governance monitoring jobs")
    p.add_argument("job", choices=["alerts", "report", "collect", "backfill", "test-aws", "test-email", "set-mode"])
    p.add_argument("value", nargs="?", default=None, help="for set-mode: live or demo")
    p.add_argument("--allow-demo", action="store_true", help="run against demo data (testing only)")
    p.add_argument("--skip-fetch", action="store_true", help="analyse stored data without calling AWS")
    p.add_argument("--profile", default=None, help="AWS CLI profile for this run (overrides aws.profile)")
    args = p.parse_args(argv)

    if args.job == "set-mode":
        # Edits ONLY "mode" in config.json (UTF-8, no BOM, atomic). Never calls AWS.
        if args.value not in ("live", "demo"):
            print("Usage: run_monitor.py set-mode live|demo")
            return 2
        try:
            set_mode(args.value)
        except (ConfigError, ValueError) as exc:
            print(f"CONFIG ERROR: {exc}")
            return 2
        db_file = "data\\costgov.db (real AWS data only)" if args.value == "live" else "data\\demo.db (synthetic)"
        print(f"Mode set to {args.value.upper()} in {cfgmod.CONFIG_PATH}. The dashboard now reads {db_file}.")
        if args.value == "live":
            print("Next: run_monitor.py test-aws --profile costgov, then run_monitor.py backfill --profile costgov")
        return 0
    if args.value is not None:
        p.error(f"unexpected argument {args.value!r}")
    setup_logging()
    cfg = load_config()
    if args.profile is not None:
        cfg["aws"]["profile"] = args.profile
    problems = validate_config(cfg)
    if problems:
        print("CONFIG ERROR: " + " ".join(problems))
        return 2

    if args.job == "alerts":
        return run_alerts(cfg, allow_demo=args.allow_demo, skip_fetch=args.skip_fetch)
    if args.job == "report":
        return run_report(cfg, allow_demo=args.allow_demo, skip_fetch=args.skip_fetch)

    if args.job in ("collect", "backfill"):
        if cfg["mode"] == "demo":
            print("Demo mode: nothing to fetch. Set \"mode\": \"live\" in config.json first.")
            return 2
        conn = db.connect(db_path(cfg))
        try:
            s = collect(cfg, conn, force_backfill=(args.job == "backfill"), progress=print)
        except ConfigError as exc:
            print(f"CONFIG ERROR: {exc}")
            return 2
        except AwsError as exc:
            print(f"FAILED: {exc}")
            return 1
        print(json.dumps(s, indent=2, default=str))
        return 0

    if args.job == "test-aws":
        aws = cfg["aws"]
        try:
            client = CostExplorerClient(make_session(aws["profile"], aws["region"]), metric=aws["metric"],
                                        include_credits_refunds=aws.get("include_credits_refunds", False))
            result = client.verify()
        except AwsError as exc:
            print(f"FAIL  sts:GetCallerIdentity  {exc}")
            return 1
        print(format_checks(result, aws["profile"]))
        return 0 if result["all_passed"] else 1

    if args.job == "test-email":
        cfg = effective_config(cfg)
        rcpt = cfg["email"].get("recipients_6h") or cfg["email"].get("recipients_12h")
        try:
            emailer.send_email(cfg, f"{cfg['email']['subject_prefix']} test e-mail",
                               "<p>This is a test e-mail from the AWS Cost Governance Dashboard.</p>",
                               "Test e-mail from the AWS Cost Governance Dashboard.", rcpt)
        except Exception as exc:
            print(f"FAILED: {exc}")
            return 1
        print(f"Test e-mail sent to {rcpt}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
