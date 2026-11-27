"""Статическая проверка Kubernetes-манифестов и Dockerfile'ов (без кластера и без Docker).

Ловит типичные ошибки до `kubectl apply`: селектор Service не совпадает с метками pod'ов, ссылка на несуществующий
ConfigMap/Secret/ключ, нет проб или лимитов, образ с тегом latest, пароль в открытом виде, обращение к localhost и т.д.

    python -m unittest discover -s tests          # из папки lab3 (нужен PyYAML: pip install pyyaml)
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

LAB3 = Path(__file__).resolve().parents[1]
K8S = LAB3 / "k8s"
LAB2 = LAB3.parent / "lab2"
NS = "eventhub"
BACKEND = ["auth-service", "user-service", "event-service", "booking-service", "payment-service", "notification-service"]
BROWSER_SIDE = {("frontend-config", "API_URL"), ("gateway-config", "CORS_ORIGINS")}
SECRET_WORDS = re.compile(r"PASSWORD|SECRET|TOKEN|API_KEY", re.I)


def load_all() -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(K8S.rglob("*.yaml")):
        if f.name == "kustomization.yaml":
            continue
        for doc in yaml.safe_load_all(f.read_text(encoding="utf-8")):
            if doc:
                out.append((f, doc))
    return out


DOCS = load_all()
KUST = yaml.safe_load((K8S / "kustomization.yaml").read_text(encoding="utf-8"))


def of_kind(kind: str) -> dict[str, dict]:
    return {d["metadata"]["name"]: d for _f, d in DOCS if d["kind"] == kind}


def workloads() -> dict[str, dict]:
    return {**of_kind("Deployment"), **of_kind("StatefulSet")}


def generated_secrets() -> dict[str, set[str]]:
    """Secret'ы, которые создаст kustomize, и их ключи (ключи берём из примера secrets.env.example)."""
    example = (K8S / "secrets" / "secrets.env.example").read_text(encoding="utf-8")
    sections: dict[str, set[str]] = {}
    current = None
    for line in example.splitlines():
        m = re.match(r"#\s*generated/(\S+)\.env", line)
        if m:
            current = m.group(1); sections[current] = set(); continue
        if current and "=" in line and not line.startswith("#"):
            sections[current].add(line.split("=", 1)[0])
    out = {}
    for g in KUST["secretGenerator"]:
        fname = Path(g["envs"][0]).stem
        key = "<db>-db" if fname.endswith("-db") else fname
        out[g["name"]] = sections[key]
    return out


class StructureTests(unittest.TestCase):
    def test_every_file_is_valid_and_namespaced(self):
        self.assertTrue(DOCS)
        for f, d in DOCS:
            for field in ("apiVersion", "kind", "metadata"):
                self.assertIn(field, d, f)
            if d["kind"] != "Namespace":
                self.assertEqual(d["metadata"].get("namespace"), NS, f"{f}: {d['kind']} {d['metadata']['name']}")

    def test_kustomization_lists_every_manifest(self):
        listed = {str(Path(r)) for r in KUST["resources"]}
        on_disk = {str(f.relative_to(K8S)) for f in K8S.rglob("*.yaml") if f.name != "kustomization.yaml"}
        self.assertEqual(listed, on_disk)
        self.assertEqual(KUST["resources"][0], "namespace.yaml")

    def test_required_objects_exist_for_every_service(self):
        deps, svcs, sts = of_kind("Deployment"), of_kind("Service"), of_kind("StatefulSet")
        for name in [*BACKEND, "gateway", "frontend"]:
            self.assertIn(name, deps, f"нет Deployment {name}")
            self.assertIn(name, svcs, f"нет Service {name}")
        for name in BACKEND:
            db = name.replace("-service", "") + "-db"
            self.assertIn(db, sts, f"нет StatefulSet {db} (database-per-service)")
            self.assertIn(db, svcs)
        self.assertIn("redis", sts)
        self.assertTrue(of_kind("ConfigMap"))
        self.assertTrue(of_kind("HorizontalPodAutoscaler"))


class DeploymentTests(unittest.TestCase):
    def test_deployment_spec_is_complete(self):
        for name, d in of_kind("Deployment").items():
            with self.subTest(name):
                spec, pod = d["spec"], d["spec"]["template"]["spec"]
                self.assertGreaterEqual(spec["replicas"], 1)
                self.assertEqual(spec["strategy"]["rollingUpdate"]["maxUnavailable"], 0)
                c = pod["containers"][0]
                self.assertRegex(c["image"], r"^eventhub/[a-z-]+:\d+\.\d+\.\d+$", "нужен фиксированный тег, не latest")
                self.assertEqual(c["imagePullPolicy"], "IfNotPresent")
                self.assertTrue(c["ports"] and c["ports"][0]["containerPort"])
                for kind in ("requests", "limits"):
                    self.assertTrue({"cpu", "memory"} <= set(c["resources"][kind]), f"{kind} cpu/memory")
                self.assertIn("livenessProbe", c)
                self.assertIn("readinessProbe", c)
                self.assertTrue(pod["securityContext"]["runAsNonRoot"])
                self.assertFalse(c["securityContext"]["allowPrivilegeEscalation"])
                self.assertFalse(pod.get("automountServiceAccountToken", True))

    def test_backend_probes_use_health_and_ready(self):
        for name in [*BACKEND, "gateway"]:
            c = of_kind("Deployment")[name]["spec"]["template"]["spec"]["containers"][0]
            with self.subTest(name):
                self.assertEqual(c["livenessProbe"]["httpGet"]["path"], "/health")
                self.assertEqual(c["readinessProbe"]["httpGet"]["path"], "/ready")
                self.assertEqual(c["startupProbe"]["httpGet"]["path"], "/health")
                self.assertTrue(c["securityContext"]["readOnlyRootFilesystem"])
                self.assertIn("/tmp", [m["mountPath"] for m in c["volumeMounts"]])
                self.assertEqual(c["ports"][0]["containerPort"], 8000)

    def test_requests_do_not_exceed_limits(self):
        def cpu(v: str) -> float:
            return float(v[:-1]) / 1000 if v.endswith("m") else float(v)

        def mem(v: str) -> float:
            units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}
            return float(v[:-2]) * units[v[-2:]]
        for name, w in workloads().items():
            for c in w["spec"]["template"]["spec"]["containers"]:
                r = c["resources"]
                with self.subTest(name):
                    self.assertLessEqual(cpu(r["requests"]["cpu"]), cpu(r["limits"]["cpu"]))
                    self.assertLessEqual(mem(r["requests"]["memory"]), mem(r["limits"]["memory"]))

    def test_probe_ports_exist(self):
        for name, w in workloads().items():
            for c in w["spec"]["template"]["spec"]["containers"]:
                ports = {p.get("name") for p in c.get("ports", [])} | {p["containerPort"] for p in c.get("ports", [])}
                for probe in ("livenessProbe", "readinessProbe", "startupProbe"):
                    if probe in c and "httpGet" in c[probe]:
                        self.assertIn(c[probe]["httpGet"]["port"], ports, f"{name}.{probe}")

    def test_hpa_targets_existing_deployments(self):
        deps = of_kind("Deployment")
        for name, h in of_kind("HorizontalPodAutoscaler").items():
            target = h["spec"]["scaleTargetRef"]["name"]
            self.assertIn(target, deps)
            self.assertLessEqual(h["spec"]["minReplicas"], h["spec"]["maxReplicas"])
            self.assertGreaterEqual(h["spec"]["minReplicas"], 1)


class ServiceTests(unittest.TestCase):
    def test_service_selectors_match_pods_and_ports(self):
        pods = {n: (w["spec"]["template"]["metadata"]["labels"], w["spec"]["template"]["spec"]["containers"]) for n, w in workloads().items()}
        for name, svc in of_kind("Service").items():
            with self.subTest(name):
                sel = svc["spec"]["selector"]
                matches = [n for n, (labels, _c) in pods.items() if all(labels.get(k) == v for k, v in sel.items())]
                self.assertEqual(len(matches), 1, f"Service {name} должен выбирать pod'ы ровно одного workload, нашлось {matches}")
                containers = pods[matches[0]][1]
                names = {p.get("name") for c in containers for p in c.get("ports", [])} | {p["containerPort"] for c in containers for p in c.get("ports", [])}
                for p in svc["spec"]["ports"]:
                    self.assertIn(p["targetPort"], names)

    def test_selectors_match_template_labels(self):
        for name, w in workloads().items():
            labels = w["spec"]["template"]["metadata"]["labels"]
            for k, v in w["spec"]["selector"]["matchLabels"].items():
                self.assertEqual(labels.get(k), v, name)

    def test_only_entry_points_are_exposed(self):
        exposed = {n for n, s in of_kind("Service").items() if s["spec"].get("type") in ("NodePort", "LoadBalancer")}
        self.assertEqual(exposed, {"gateway", "frontend"}, "наружу открыты только UI и gateway; БД и сервисы — только внутри кластера")

    def test_stateful_sets_use_headless_services(self):
        svcs = of_kind("Service")
        for name, s in of_kind("StatefulSet").items():
            self.assertEqual(svcs[s["spec"]["serviceName"]]["spec"].get("clusterIP"), "None", name)


class ConfigAndSecretTests(unittest.TestCase):
    def test_all_references_resolve(self):
        cms = {n: set(d.get("data", {})) for n, d in of_kind("ConfigMap").items()}
        secrets = generated_secrets()
        for name, w in workloads().items():
            for c in w["spec"]["template"]["spec"]["containers"]:
                for ef in c.get("envFrom", []):
                    self.assertIn(ef["configMapRef"]["name"], cms, f"{name}: envFrom")
                for e in c.get("env", []):
                    src = e.get("valueFrom", {})
                    if "configMapKeyRef" in src:
                        r = src["configMapKeyRef"]
                        self.assertIn(r["key"], cms.get(r["name"], set()), f"{name}: {e['name']} → ConfigMap {r['name']}.{r['key']}")
                    if "secretKeyRef" in src:
                        r = src["secretKeyRef"]
                        self.assertIn(r["name"], secrets, f"{name}: Secret {r['name']}")
                        self.assertIn(r["key"], secrets[r["name"]], f"{name}: Secret {r['name']}.{r['key']}")

    def test_no_plaintext_secrets_in_git(self):
        self.assertFalse(of_kind("Secret"), "Secret'ы не лежат в Git — их генерирует kustomize из secrets/generated/*.env")
        for name, cm in of_kind("ConfigMap").items():
            for key in cm.get("data", {}):
                self.assertNotRegex(key, SECRET_WORDS, f"секретный ключ {key} в ConfigMap {name}")
        for name, w in workloads().items():
            for c in w["spec"]["template"]["spec"]["containers"]:
                for e in c.get("env", []):
                    if SECRET_WORDS.search(e["name"]):
                        self.assertNotIn("value", e, f"{name}: {e['name']} задан открытым текстом")
        gitignore = (LAB3 / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("k8s/secrets/generated/", gitignore)

    def test_each_service_gets_only_its_own_db_password(self):
        for name in BACKEND:
            c = of_kind("Deployment")[name]["spec"]["template"]["spec"]["containers"][0]
            refs = {e["valueFrom"]["secretKeyRef"]["name"] for e in c["env"] if "secretKeyRef" in e.get("valueFrom", {})}
            dbs = {r for r in refs if r.endswith("-db-credentials")}
            self.assertEqual(dbs, {name.replace("-service", "") + "-db-credentials"}, name)

    def test_services_talk_through_kubernetes_dns_not_localhost(self):
        for name, cm in of_kind("ConfigMap").items():
            for key, value in cm.get("data", {}).items():
                if (name, key) in BROWSER_SIDE:
                    continue        # адреса с точки зрения БРАУЗЕРА пользователя (он вне кластера): через port-forward это localhost
                self.assertNotIn("localhost", str(value), f"{name}.{key}")
                self.assertNotIn("127.0.0.1", str(value), f"{name}.{key}")
        common = of_kind("ConfigMap")["eventhub-common"]["data"]
        for name in BACKEND:
            self.assertEqual(common[name.upper().replace("-", "_") + "_URL"], f"http://{name}:8000")
        for name in BACKEND:
            cm = of_kind("ConfigMap")[f"{name}-config"]["data"]
            self.assertEqual(cm["DATABASE_HOST"], name.replace("-service", "") + "-db")


@unittest.skipUnless(LAB2.exists(), "рядом нет lab2")
class DockerfileTests(unittest.TestCase):
    def dockerfiles(self):
        out = {f"{n}": LAB2 / "services" / n / "Dockerfile" for n in BACKEND}
        out["gateway"] = LAB2 / "gateway" / "Dockerfile"
        return out

    def test_backend_dockerfiles_follow_best_practices(self):
        for name, path in self.dockerfiles().items():
            text = path.read_text(encoding="utf-8")
            lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
            with self.subTest(name):
                self.assertEqual(sum(ln.startswith("FROM ") for ln in lines), 2, "multi-stage сборка")
                self.assertTrue(all("slim" in ln or "alpine" in ln for ln in lines if ln.startswith("FROM ")), "небольшой базовый образ")
                self.assertRegex(text, r"\nUSER 10001", "запуск не от root")
                self.assertRegex(text, r'\nCMD \["gunicorn"', "CMD в exec-форме")
                self.assertNotRegex(text, r"(?im)^(ENV|ARG)\s+.*(PASSWORD|SECRET|TOKEN)", "секреты не зашиваются в образ")
                req = text.index("requirements.txt")
                code = text.index("COPY --chown=root:root libs/microkit/microkit")
                self.assertLess(req, code, "зависимости копируются раньше кода — кэш слоёв")
                self.assertIn("HEALTHCHECK", text)
                ignore = path.with_name("Dockerfile.dockerignore").read_text(encoding="utf-8")
                self.assertIn("\n*\n", ignore, ".dockerignore: всё исключено, кроме явно перечисленного")
        self.assertTrue((LAB2 / ".dockerignore").exists())
        self.assertTrue((LAB2 / "frontend" / ".dockerignore").exists())
        self.assertRegex((LAB2 / "frontend" / "Dockerfile").read_text(encoding="utf-8"), r"nginx-unprivileged")

    def test_images_match_compose_and_build_script(self):
        compose = yaml.safe_load((LAB2 / "docker-compose.yml").read_text(encoding="utf-8"))
        compose_images = {s["image"] for s in compose["services"].values() if s.get("image", "").startswith("eventhub/")}
        k8s_images = {w["spec"]["template"]["spec"]["containers"][0]["image"] for w in of_kind("Deployment").values()}
        self.assertEqual(compose_images, k8s_images, "одни и те же образы для Docker Compose и Kubernetes")


if __name__ == "__main__":
    unittest.main()
