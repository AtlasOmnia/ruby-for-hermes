"""Fictional orchard visit. Only an explicit port/model pair enables loopback advice."""
import argparse
from tempfile import TemporaryDirectory

from ruby import watch_controls
from ruby.followthrough_local import LocalModel
from ruby.followthrough_trial import Trial, fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", type=int)
    parser.add_argument("--model")
    args = parser.parse_args()
    if (args.port is None) != (args.model is None):
        parser.error("supply --port and --model together")
    advisor = None if args.port is None else LocalModel(args.port, args.model).complete
    with TemporaryDirectory() as root:
        trial = Trial.create(root)
        print("Synthetic only. No real delivery. Consent:", watch_controls.command(trial.data)["state"])
        watch_controls.command(trial.data, "opt-in")
        trial.start()
        out = trial.cycle(1, advisor=advisor, **fixture())
        print("Calendar VISIT:", trial.status("VISIT")["status"])
        print("Advice:", "off" if advisor is None else args.model, "fallback:", out["fallback"])
        print(out["briefing"])
        reopened = Trial(trial.data)
        assert reopened.pending() == (out["id"], out["briefing"])
        print("Pending after restart:", out["id"])
        reopened.retry(lose_ack=True)
        print("Acknowledgement lost. Still pending:", reopened.pending()[0])
        receipt = Trial(trial.data).retry()
        assert receipt == out["id"] and reopened.receipts() == [(receipt, out["briefing"])]
        print("Simulated receipt:", receipt, "count:", len(reopened.receipts()))
        print("Consent:", watch_controls.command(trial.data, "revoke")["state"])


if __name__ == "__main__":
    main()
