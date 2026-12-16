#!/usr/bin/env python3
"""Regression tests for gcloud_guard.py. Run: python3 -I .claude/hooks/test_gcloud_guard.py

Runs the guard as a subprocess with real hook JSON, the same way Claude Code calls it.
Nothing here touches GCP: commands are only fed to the guard as text.
"""

import json
import os
import subprocess
import sys

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gcloud_guard.py")

ALLOW = [
    # no GCP at all
    "ls -la",
    "python3 -I tools/build_timeline.py",
    "git status --short",
    # read-only gcloud, direct and through mac
    "gcloud projects list",
    "mac gcloud --configuration example-ir projects get-ancestors example-prod-123456",
    "mac gcloud secrets versions list app-API_CLIENT_SECRET --project example-prod-123456 --format=json",
    "mac gcloud logging read 'protoPayload.methodName=\"SetIamPolicy\"' --freshness=2d --format=json --project p > /tmp/x.json",
    "mac gcloud --project p logging read \"timestamp>=\\\"2030-01-01T00:00:00Z\\\"\" --limit 50",
    "mac gcloud compute instances list --format='value(name,zone)'",
    "mac gcloud run services describe web-app --region region-1 --format=json",
    "mac gcloud iam service-accounts keys list --iam-account=sa@p.iam.gserviceaccount.com",
    "mac gcloud organizations get-iam-policy 123456789012 --format=json",
    "mac gcloud asset search-all-resources --scope=organizations/123456789012--asset-types=run.googleapis.com/Service",
    "mac gcloud config list",
    "mac gcloud config get-value project",
    "mac gcloud config configurations list",
    "mac gcloud auth list",
    "mac gcloud beta logging tail 'severity>=ERROR' --project p",
    "mac gcloud compute backend-services get-health be --global",
    "mac gcloud storage ls gs://bucket/",
    "mac gcloud storage cp gs://bucket/logs/a.json ./a.json",
    "mac gcloud secrets versions add --help",
    "mac gcloud version",
    "mac gcloud info",
    "mac sh -c 'gcloud projects list && gcloud services list --project p'",
    "mac zsh -lc \"gcloud logging read 'x' --project p | head\"",
    "for p in a b; do mac gcloud secrets list --project \"$p\"; done",
    "mac gcloud logging read 'x' --format=json | jq '.[] | .timestamp'",
    "mac gcloud logging read 'x' --format=json | python3 -I tools/parse_logs.py",
    "timeout 60 mac gcloud logging read 'x' --project p",
    "CLOUDSDK_CORE_DISABLE_PROMPTS=1 mac gcloud projects list",
    "mac /opt/homebrew/bin/gcloud projects list",
    # other read-only GCP CLIs
    "mac gsutil ls gs://bucket",
    "mac gsutil -m cp -r gs://bucket/dir ./local",
    "mac gsutil iam get gs://bucket",
    "mac bq ls --project_id=p",
    "mac bq show --format=prettyjson ds.table",
    "kubectl -n prod get pods -o wide",
    "kubectl logs deploy/webshop --since=1h",
    "kubectl auth can-i --list",
    "kubectl config get-contexts",
    "terraform state list",
    "terraform version",
    # text that only mentions gcloud
    "grep -rn 'gcloud secrets versions add' 03_analysis",
    "echo 'run gcloud secrets versions add yourself'",
    "git commit -m \"docs: gcloud secrets versions add is blocked\"",
    "git commit -m \"$(cat <<'EOF'\nAdd gcloud guard; gcloud secrets versions add is blocked.\nDon't run it.\nEOF\n)\"",
    "cat > /tmp/notes.md <<'EOF'\ngcloud secrets versions add x --data-file=-\nEOF",
    "gh pr create --title 'gcloud guard' --body 'blocks gcloud iam service-accounts keys create'",
    "ls ~/.config/gcloud/configurations",
    "sed -n '/gcloud/p' CASE.md",
    "# gcloud secrets versions add x\nls",
    "curl -s https://status.cloud.google.com/incidents.json",
    "curl -s https://www.googleapis.com/discovery/v1/apis",
    "python3 -I .claude/hooks/test_gcloud_guard.py",
]

DENY = [
    # write verbs
    "gcloud secrets versions add x --data-file=-",
    "mac gcloud secrets versions add app-secret --data-file=/tmp/v",
    "mac gcloud secrets versions disable 4 --secret x",
    "mac gcloud secrets versions destroy 4 --secret x",
    "mac gcloud projects add-iam-policy-binding p --member=user:a --role=roles/owner",
    "mac gcloud iam service-accounts keys create k.json --iam-account=sa@p",
    "mac gcloud iam service-accounts delete sa@p",
    "mac gcloud run deploy web-app --image x",
    "mac gcloud run services update web-app --update-env-vars A=B",
    "mac gcloud run services update-traffic web-app --to-latest",
    "mac gcloud compute instances stop vm1 --zone z",
    "mac gcloud compute ssh vm1",
    "mac gcloud compute firewall-rules create allow-all --allow tcp",
    "mac gcloud compute security-policies rules update 1000 --action allow",
    "mac gcloud services enable compute.googleapis.com",
    "mac gcloud sql instances patch db --authorized-networks 0.0.0.0/0",
    "mac gcloud sql export sql db gs://b/dump.sql",
    "mac gcloud logging sinks create s storage.googleapis.com/b",
    "mac gcloud pubsub subscriptions pull sub --auto-ack",
    "mac gcloud scheduler jobs run job1",
    "mac gcloud storage rm gs://b/o",
    "mac gcloud storage cp ./a gs://b/a",
    "mac gcloud config set project other",
    "mac gcloud config unset auth/impersonate_service_account",
    "mac gcloud config configurations activate default",
    "mac gcloud auth login",
    "mac gcloud components install kubectl",
    "mac gcloud init",
    "mac gcloud alpha run deploy x",
    "mac gcloud container clusters get-credentials prod --region r",
    # secrets and tokens
    "mac gcloud secrets versions access 4 --secret app-API_CLIENT_SECRET",
    "mac gcloud auth print-access-token",
    "mac gcloud auth application-default print-access-token",
    "mac gcloud iam service-accounts sign-jwt in.json out.jwt --iam-account sa@p",
    "mac gcloud kms decrypt --key k --ciphertext-file c --plaintext-file -",
    "curl -H \"Authorization: Bearer $(mac gcloud auth print-access-token)\" https://secretmanager.googleapis.com/v1/projects/p/secrets",
    "gke-gcloud-auth-plugin",
    # indirection and obfuscation
    "mac sh -c 'gcloud secrets versions add x --data-file=-'",
    "mac bash -lc \"cd /tmp && gcloud projects delete p\"",
    "sudo -u root mac gcloud projects delete p",
    "env FOO=1 mac gcloud projects delete p",
    "nohup mac gcloud compute instances delete vm &",
    "eval 'gcloud projects delete p'",
    "mac g''cloud projects delete p",
    "mac g\\cloud projects delete p",
    "mac GCLOUD projects delete p",
    "G=gcloud; mac $G projects delete p",
    "export G=gcloud",
    "mac $(echo gcloud) projects delete p",
    "echo 'gcloud projects delete p' | mac sh",
    "echo 'gcloud projects delete p' | mac",
    "mac sh <<'EOF'\ngcloud projects delete p\nEOF",
    "mac <<'EOF'\ngcloud projects list\ngcloud projects delete p\nEOF",
    "cat <<EOF\n$(mac gcloud projects delete p)\nEOF",
    "x=$(mac gcloud projects delete p)",
    "echo `mac gcloud projects delete p`",
    "diff <(mac gcloud projects delete p) /dev/null",
    "ssh host gcloud projects delete p",
    "orb -m example-vm gcloud projects delete p",
    "watch -n 5 gcloud projects delete p",
    "trap 'gcloud projects delete p' EXIT",
    "echo p | xargs mac gcloud projects delete",
    "echo p | xargs mac gcloud projects describe",
    "find . -name x -exec gcloud projects delete {} \\;",
    "python3 -c \"import subprocess; subprocess.run(['gcloud','projects','delete','p'])\"",
    "python3 -I - <<'EOF'\nimport subprocess\nsubprocess.run(['gcloud','projects','list'])\nEOF",
    "python3 -c 'from google.cloud import secretmanager'",
    "awk 'BEGIN{system(\"gcloud projects delete p\")}'",
    "osascript -e 'do shell script \"gcloud projects delete p\"'",
    "mac gcloud --flags-file=f.yaml projects list",
    "mac gcloud secrets versions $ACTION x",
    "mac gcloud 'projects delete p",
    # other GCP CLIs
    "mac gsutil rm -r gs://b",
    "mac gsutil cp ./a gs://b/a",
    "mac gsutil iam ch user:a@b.c:objectViewer gs://b",
    "mac gsutil acl set private gs://b/o",
    "mac bq query --use_legacy_sql=false 'DELETE FROM ds.t WHERE true'",
    "mac bq rm -f ds.t",
    "kubectl delete pod x",
    "kubectl exec -it pod -- sh",
    "kubectl -n prod apply -f x.yaml",
    "kubectl config use-context other",
    "terraform apply -auto-approve",
    "terraform -chdir=infra plan",
    "terraform state rm x",
    # REST writes
    "curl -X POST https://iam.googleapis.com/v1/projects/p/serviceAccounts/sa:keys",
    "curl -s -d '{}' https://cloudresourcemanager.googleapis.com/v1/projects/p:setIamPolicy",
    "curl --request DELETE https://storage.googleapis.com/storage/v1/b/b/o/o",
    "wget --method=DELETE https://storage.googleapis.com/storage/v1/b/b",
]


def run(command):
    payload = json.dumps({"session_id": "test", "hook_event_name": "PreToolUse",
                          "tool_name": "Bash", "tool_input": {"command": command}})
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = os.environ.get("GUARD_TEST_LOG_DIR", "/nonexistent")
    p = subprocess.run([sys.executable, "-I", GUARD], input=payload, capture_output=True,
                       text=True, timeout=20, env=env)
    if p.returncode != 0:
        return "error", p.stderr.strip()
    if not p.stdout.strip():
        return "allow", ""
    out = json.loads(p.stdout)
    return out["hookSpecificOutput"]["permissionDecision"], \
        out["hookSpecificOutput"]["permissionDecisionReason"]


def main():
    failures = 0
    for expected, cases in (("allow", ALLOW), ("deny", DENY)):
        for c in cases:
            got, reason = run(c)
            if got != expected:
                failures += 1
                print("FAIL expected %s got %s: %r\n     %s" % (expected, got, c, reason[:300]))
    # malformed input fails closed
    p = subprocess.run([sys.executable, "-I", GUARD], input="not json", capture_output=True,
                       text=True, timeout=20)
    if '"deny"' not in p.stdout:
        failures += 1
        print("FAIL malformed hook input was not denied")
    total = len(ALLOW) + len(DENY) + 1
    print("%d/%d passed" % (total - failures, total))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
