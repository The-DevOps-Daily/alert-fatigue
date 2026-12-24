"""Extract the PrometheusRule groups and the default Alertmanager config from a `helm template` render of kube-prometheus-stack."""
import base64, sys, yaml

src, rules_out, am_out = sys.argv[1:4]
groups, am = [], None
for doc in yaml.safe_load_all(open(src)):
    if not doc:
        continue
    if doc.get("kind") == "PrometheusRule":
        groups.extend(doc["spec"]["groups"])
    if doc.get("kind") == "Secret" and "alertmanager.yaml" in doc.get("data", {}):
        am = base64.b64decode(doc["data"]["alertmanager.yaml"]).decode()
yaml.safe_dump({"groups": groups}, open(rules_out, "w"), sort_keys=False, width=1000)
open(am_out, "w").write(am)
print(len(groups), "groups,", sum(1 for g in groups for r in g["rules"] if "alert" in r), "alerts,",
      sum(1 for g in groups for r in g["rules"] if "record" in r), "recording rules")
