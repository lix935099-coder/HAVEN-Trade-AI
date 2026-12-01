"""Check simulated US, EU and refusal cases against a running local demo."""

import argparse
import json
from io import BytesIO
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "trade"


def fetch(url, *, payload=None):
    if payload is None:
        request = Request(url)
    else:
        request = Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
    with urlopen(request, timeout=10) as response:
        return response.read()


def smoke(api_url, frontend_url):
    page = fetch(frontend_url).decode()
    assert "HAVEN Trade AI" in page and "商品工作台" in page
    capabilities = json.loads(fetch(api_url.rstrip("/") + "/capabilities"))
    assert capabilities["application_mode"] == "demo"
    assert capabilities["policy_dataset"] == "simulated"
    assert capabilities["storage_type"] == "memory"
    print("Frontend HTTP 200: HAVEN Trade AI workbench; API confirms simulated demo mode.")

    api = api_url.rstrip("/") + "/api/v3/trade"
    fixture = json.loads((FIXTURES / "gold_skus.json").read_text(encoding="utf-8"))
    names = {"us", "eu-de", "unknown-hs", "missing-vat-treatment"}
    for case in fixture["cases"]:
        if case["case"] not in names:
            continue
        request, expected = case["request"], case["expected"]
        result = json.loads(fetch(api + "/calculate", payload=request))
        assert result["status"] == expected["status"]
        assert result["tax"]["reason"] == expected.get("reason")
        evidence = result["evidence_pack"]
        assert evidence["snapshot_id"] == result["snapshot_id"]
        assert evidence["policy_dataset"]["source_kind"] == "simulated"
        assert evidence["policy_dataset"]["version"]
        assert evidence["input_provenance"] == "caller_provided"
        assert evidence["rounding"]["cent_mode"] == "ROUND_HALF_UP"
        if result["profit"] is None:
            assert result["tax"]["tax_items"] == []
            print(f'{case["case"]}: {result["status"]}, {result["tax"]["reason"]}, no tax or profit amounts.')
            continue
        tax = {item["fee_type"]: item["amount"]["amount"] for item in result["tax"]["tax_items"]}
        profit = result["profit"]["contribution_profit"]
        assert tax == expected["tax_amounts"]
        assert profit["amount"] == expected["contribution_profit"]
        scenario_request = {
            "product": request["product"], "baseline_as_of": request["as_of"],
            "scenario_as_of": request["as_of"], "adjustments": {"duty_rate": "0.20"},
            "constraints": {"max_price_increase": "0.10"},
        }
        package = fetch(api + "/scenarios?format=zip", payload=scenario_request)
        with ZipFile(BytesIO(package)) as archive:
            pack = json.loads(archive.read("evidence_pack.json"))
            manifest = json.loads(archive.read("manifest.json"))
            assert pack["snapshot_id"] == manifest["snapshot_id"]
            assert pack["policy_dataset"] == manifest["policy_dataset"] == evidence["policy_dataset"]
            report = archive.read("report.html").decode()
            assert pack["snapshot_id"] in report and evidence["policy_dataset"]["label"] in report
            pricing = [
                row["profit"]["revenue"]["amount"]
                for row in pack["outcomes"] if row["kind"] == "pass_through"
            ]
            assert pricing == expected["scenario_prices"]
        print(f'{case["case"]}: {tax}, contribution {profit["amount"]} {profit["currency"]}, prices {pricing}, ZIP verified.')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--frontend-url", default="http://127.0.0.1:3000")
    args = parser.parse_args()
    smoke(args.api_url, args.frontend_url)
