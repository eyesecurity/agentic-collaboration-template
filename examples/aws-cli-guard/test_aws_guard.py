#!/usr/bin/env python3
"""Regression tests for aws_guard.py. Run: python3 -I .claude/hooks/test_aws_guard.py
(or, before install: python3 -I examples/aws-cli-guard/test_aws_guard.py).

Runs the guard as a subprocess with real hook JSON, the same way Claude Code calls it.
Nothing here touches AWS: commands are only fed to the guard as text.
Expected verdicts: allow (no output), ask (the person approves), deny (blocked).
"""

import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "aws_guard.py")

ALLOW = [
    # no AWS at all
    "echo ok",
    "ls -la",
    "git status --short",
    "python3 -I tools/vmdk_inventory.py --help",
    # aws only mentioned as an argument
    "grep -r 'aws s3 rm' notes.md",
    "git commit -m 'aws guard'",
    'echo "aws"',
    "cat notes/aws.md",
    # read-only calls
    "aws sts get-caller-identity",
    "aws ec2 describe-instances --region eu-west-1 | jq '.Reservations'",
    "aws s3 ls s3://bucket",
    "aws s3 ls",
    "aws cloudtrail lookup-events --max-results 50",
    "aws logs start-query --log-group-name g --start-time 1 --end-time 2 --query-string 'fields @message'",
    "aws logs get-query-results --query-id abc",
    "aws logs filter-log-events --log-group-name g",
    "aws iam list-users",
    "aws iam get-account-authorization-details",
    "aws ssm get-parameter --name /x",
    "aws s3api get-object --bucket b --key k 01_raw/x/k",
    "aws ec2 wait instance-running --instance-ids i-1",
    "aws dynamodb scan --table-name t",
    "aws ec2 describe-instances --output json > 01_raw/x/instances.json",
    # downloads to the local machine
    "aws s3 cp s3://b/log.gz 01_raw/x/",
    "aws s3 cp --recursive s3://b/prefix 01_raw/x/",
    "aws s3 sync s3://b/prefix 01_raw/x/",
    # help, version, local config reads
    "aws",
    "aws --version",
    "aws help",
    "aws ec2 terminate-instances help",
    "aws configure list",
    "aws configure list-profiles",
    "aws configure get region",
    # global options and wrappers
    "aws --profile p --region r ec2 describe-instances",
    "aws --region=r --output=json iam list-roles",
    "aws --no-cli-pager --debug s3 ls",
    "sudo aws iam list-users",
    "sudo -u analyst aws iam list-users",
    "env AWS_PROFILE=p aws s3 ls",
    "AWS_PROFILE=p AWS_REGION=eu-west-1 aws s3 ls",
    "timeout 30 aws s3 ls",
    "timeout -s KILL 30 aws s3 ls",
    "nice -n 10 aws s3 ls",
    "/usr/local/bin/aws s3 ls",
    "sh -c 'aws s3 ls s3://b'",
    "bash -lc \"aws sts get-caller-identity\"",
    "echo $(aws sts get-caller-identity)",
    "echo `aws sts get-caller-identity`",
    "aws-vault exec p -- aws s3 ls",
    "aws ec2 describe-regions && aws s3 ls",
    "ls; aws iam list-roles\naws iam list-users",
    'ls ~/.aws/',
    'cat ~/.aws/config',
    'ls *.log',
    "grep '[a-z]' notes.md",
    'python3 -m awscli s3 ls',
    'aws s3 --profile p ls s3://b',
    "git commit -F - <<'EOF'\nAdd examples/aws-cli-guard\naws s3 rm is now guarded\nEOF",
    'cat <<EOF > notes.md\naws s3 rm is dangerous\nEOF',
    "cat <<'EOF'\n$(aws s3 rm s3://b/k)\nEOF",
    "tee notes.md <<< 'aws s3 rm s3://b'",
    "bash <<'EOF'\naws s3 ls\nEOF",
    "python3 - <<'EOF'\nprint('hello')\nEOF",
]

ASK = [
    # writes
    "aws s3 rm s3://b/k",
    "aws ec2 terminate-instances --instance-ids i-1",
    "aws iam create-access-key --user-name x",
    "aws s3 cp ./f s3://b/",
    "aws s3 cp ./f s3://b/ --exclude x",
    "aws s3 cp s3://a/k s3://b/k",
    "aws s3 cp --exclude x s3://b/k ./k",
    "aws s3 mv s3://b/a ./a",
    "aws s3 sync ./dir s3://b/",
    "aws s3 mb s3://new",
    "aws s3 rb s3://old --force",
    "aws s3api put-object --bucket b --key k --body f",
    "aws ec2 run-instances --image-id ami-1",
    "aws ec2 stop-instances --instance-ids i-1",
    "aws ec2 modify-instance-attribute --instance-id i-1 --no-disable-api-termination",
    "aws iam attach-role-policy --role-name r --policy-arn arn",
    "aws lambda invoke --function-name f out.json",
    "aws logs delete-log-group --log-group-name g",
    "aws ssm send-command --document-name AWS-RunShellScript --targets Key=x,Values=y",
    "aws athena start-query-execution --query-string 'select 1'",
    "aws configure set region x",
    "aws configure",
    "aws newservice do-something",
    # the same through wrappers and global options
    "sudo aws s3 rm s3://b/k",
    "env AWS_PROFILE=p aws s3 rm s3://b/k",
    "AWS_PROFILE=p aws s3 rm s3://b/k",
    "timeout 30 aws ec2 terminate-instances --instance-ids i-1",
    "/usr/local/bin/aws s3 rm s3://b/k",
    "aws --profile p --region r s3 rm s3://b/k",
    "aws --region=r iam delete-user --user-name x",
    "sh -c 'aws s3 rm s3://b/k'",
    "bash -lc \"aws s3 rm s3://b/k\"",
    "echo $(aws s3 rm s3://b/k)",
    "echo \"$(aws s3 rm s3://b/k)\"",
    "echo `aws s3 rm s3://b/k`",
    "aws-vault exec p -- aws s3 rm s3://b/k",
    "aws-vault exec p aws s3 rm s3://b/k",
    "ls && aws s3 rm s3://b/k",
    "aws ec2 describe-instances; aws ec2 stop-instances --instance-ids i-1",
    "aws s3 ls\naws s3 rm s3://b/k",
    "aws s3 ls | xargs -n1 aws s3 rm",
    # cannot be verified: ask, never allow
    "eval \"aws s3 ls\"",
    "echo s3://b/k | xargs aws s3 rm",
    "python3 -c \"import os; os.system('aws s3 rm s3://b/k')\"",
    "perl -e 'system(\"aws s3 rm s3://b/k\")'",
    "A=aws; $A s3 rm s3://b/k",
    "aws $CMD",
    "aws s3 $OP s3://b",
    "aws ${SVC} delete-thing",
    "echo 'aws s3 rm s3://b/k' | bash",
    "bash <<EOF\naws s3 rm s3://b/k\nEOF",
    "aws s3 ls 'unbalanced",
    "ssh jumphost aws s3 rm s3://b/k",
    "watch -n 5 aws s3 rm s3://b/k",
    'a\\ws s3 rm s3://b/k',
    "'a'ws s3 rm s3://b/k",
    'aw""s s3 rm s3://b/k',
    '/usr/local/bin/a[w]s s3 rm s3://b/k',
    '/usr/local/bin/a?s s3 rm s3://b/k',
    "$'\\141ws' s3 rm s3://b/k",
    'python3 -m awscli s3 rm s3://b/k',
    'find . -name x -exec aws s3 rm s3://b/k \\;',
    '(aws s3 rm s3://b/k)',
    '{ aws s3 rm s3://b/k; }',
    'if true; then aws s3 rm s3://b/k; fi',
    'AWS_PROFILE=p command aws s3 rm s3://b/k',
    'aws s3 rm s3://b/k 2>/dev/null',
    'exec -a x aws s3 rm s3://b/k',
    'doas aws s3 rm s3://b/k',
    'aws s3 --profile p rm s3://b/k',
    "sh <<'EOF'\nls\naws ec2 terminate-instances --instance-ids i-1\nEOF",
    'sudo bash <<EOF\naws s3 rm s3://b/k\nEOF',
    "bash <<< 'aws s3 rm s3://b/k'",
    "python3 <<'EOF'\nimport os; os.system('aws s3 rm s3://b/k')\nEOF",
    'cat <<EOF | bash\naws s3 rm s3://b/k\nEOF',
    'cat <<EOF\n$(aws s3 rm s3://b/k)\nEOF',
    'git commit -F - <<EOF\n`aws s3 rm s3://b/k`\nEOF',
    'bash <<-EOF\n\taws s3 rm s3://b/k\n\tEOF',
    'cat <<EOF\naws s3 rm s3://b/k\n',
]

DENY = [
    # secret values and credentials
    "aws secretsmanager get-secret-value --secret-id x",
    "aws secretsmanager batch-get-secret-value --secret-id-list x",
    "aws ssm get-parameter --name /x --with-decryption",
    "aws ssm get-parameters --names /x /y --with-decryption",
    "aws ssm get-parameters-by-path --path / --recursive --with-decryption",
    "aws sts assume-role --role-arn arn:aws:iam::1:role/r --role-session-name s",
    "aws sts get-session-token",
    "aws sts get-federation-token --name n",
    "aws configure export-credentials",
    "aws configure export-credentials --format env",
    "aws configure get aws_secret_access_key",
    "aws configure get aws_access_key_id",
    "aws configure get aws_session_token --profile p",
    "aws ecr get-login-password",
    "aws ecr get-authorization-token",
    "aws codeartifact get-authorization-token --domain d",
    "aws s3 presign s3://b/k",
    "aws kms decrypt --ciphertext-blob fileb://x",
    "aws kms generate-data-key --key-id k",
    "aws ec2 get-password-data --instance-id i-1",
    "aws rds generate-db-auth-token --hostname h --port 5432 --username u",
    "aws eks get-token --cluster-name c",
    "aws sso get-role-credentials --role-name r --account-id 1 --access-token t",
    "aws redshift get-cluster-credentials --cluster-identifier c --db-user u",
    # credential files
    "cat ~/.aws/credentials",
    "cat $HOME/.aws/credentials",
    "less /home/u/.aws/credentials",
    "grep key ~/.aws/credentials",
    "cp ~/.aws/credentials /tmp/c",
    "cat ~/.aws/sso/cache/abc.json",
    "ls ~/.aws/cli/cache",
    # the same through wrappers, global options and substitution
    "sudo aws secretsmanager get-secret-value --secret-id x",
    "aws --profile p secretsmanager get-secret-value --secret-id x",
    "sh -c 'aws ssm get-parameter --name /x --with-decryption'",
    "echo $(aws ecr get-login-password) | docker login --username AWS --password-stdin r",
    "aws-vault exec p -- aws sts get-session-token",
    # deny beats ask beats allow
    "aws s3 ls; aws sts get-session-token",
    "aws s3 rm s3://b/k; cat ~/.aws/credentials",
    'cat ~/.aws/cred*',
    'cat ~/.aws/*',
    'cd ~/.aws && cat credentials',
    'python3 -m awscli secretsmanager get-secret-value --secret-id x',
    'a\\ws sts get-session-token',
    "bash <<'EOF'\naws sts get-session-token\nEOF",
]

NON_BASH = [
    {"tool_name": "Read", "tool_input": {"file_path": "/x/notes.md"}},
    {"tool_name": "Bash", "tool_input": {}},
]


def project_dir():
    d = os.environ.get("GUARD_TEST_LOG_DIR")
    return d or tempfile.mkdtemp(prefix="aws-guard-test-")


def run_raw(stdin, env_dir):
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = env_dir
    return subprocess.run([sys.executable, "-I", GUARD], input=stdin, capture_output=True,
                          text=True, timeout=20, env=env)


def decision(p):
    if p.returncode != 0:
        return "error", p.stderr.strip()
    if not p.stdout.strip():
        return "allow", ""
    out = json.loads(p.stdout)["hookSpecificOutput"]
    return out["permissionDecision"], out.get("permissionDecisionReason", "")


def run(command, env_dir):
    payload = json.dumps({"session_id": "test", "hook_event_name": "PreToolUse",
                          "tool_name": "Bash", "tool_input": {"command": command}})
    return decision(run_raw(payload, env_dir))


def hook_command():
    """The registered hook command: from the snippet before install, from settings after."""
    for path in (os.path.join(HERE, "settings.snippet.json"),
                 os.path.join(os.path.dirname(HERE), "settings.json")):
        try:
            with open(path) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        for entries in data.get("hooks", {}).values():
            for entry in entries:
                for h in entry.get("hooks", []):
                    if "aws_guard.py" in h.get("command", ""):
                        return h["command"]
    return None


def main():
    env_dir = project_dir()
    failures, total = 0, 0

    def fail(msg):
        nonlocal failures
        failures += 1
        print("FAIL " + msg)

    for expected, cases in (("allow", ALLOW), ("ask", ASK), ("deny", DENY)):
        for c in cases:
            total += 1
            got, reason = run(c, env_dir)
            if got != expected:
                fail("expected %s got %s: %r\n     %s" % (expected, got, c, reason[:300]))
            elif expected != "allow" and "aws-guard" not in reason:
                fail("reason does not name the guard: %r" % c)
            elif expected == "deny" and "! <command>" not in reason:
                fail("deny reason does not offer the `! <command>` route: %r" % c)

    for payload in NON_BASH:
        total += 1
        got, _ = decision(run_raw(json.dumps(payload), env_dir))
        if got != "allow":
            fail("non-Bash or empty input was not allowed: %r" % payload)

    # Malformed hook input fails closed.
    total += 1
    if decision(run_raw("not json", env_dir))[0] != "deny":
        fail("malformed hook input was not denied")

    # Decisions are logged for commands that mention aws, not for others.
    total += 1
    log = os.path.join(env_dir, ".claude", "aws-guard.log")
    if os.environ.get("GUARD_TEST_LOG_DIR") is None:
        try:
            with open(log) as fh:
                lines = [json.loads(l) for l in fh]
            if not any(l.get("command") == "aws s3 rm s3://b/k" for l in lines) or \
                    any(l.get("command") == "ls -la" for l in lines):
                fail("log does not hold the expected entries")
        except (OSError, ValueError) as e:
            fail("log missing or unreadable: %s" % e)

    # The registered command fails closed when the script is missing (exit 2 blocks).
    total += 1
    cmd = hook_command()
    if cmd is None:
        fail("no registered hook command found next to the test (snippet or settings.json)")
    else:
        empty = tempfile.mkdtemp(prefix="aws-guard-missing-")
        p = subprocess.run(["bash", "-c", cmd], input="{}", capture_output=True, text=True,
                           timeout=20, env=dict(os.environ, CLAUDE_PROJECT_DIR=empty))
        if p.returncode != 2:
            fail("hook command with a missing script exited %d, not 2" % p.returncode)

    # Speed: a command without aws must be cheap (Python start-up dominates).
    total += 1
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls -la"}})
    t0 = time.monotonic()
    for _ in range(5):
        run_raw(payload, env_dir)
    avg = (time.monotonic() - t0) / 5
    if avg > 0.3:
        fail("average time for a non-aws command is %.0f ms (limit 300 ms)" % (avg * 1000))

    print("%d/%d passed" % (total - failures, total))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
