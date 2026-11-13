import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from identity_score import summarize

def test_summarize():
    r = summarize([0.2, 0.4, 0.6, 0.8], 5)
    assert r["frames"] == 5 and abs(r["con_cara_%"] - 80.0) < 1e-9
    assert abs(r["media"] - 0.5) < 1e-9 and abs(r[">=0.5_%"] - 50.0) < 1e-9
    assert summarize([], 10)["con_cara_%"] == 0.0

if __name__ == "__main__":
    test_summarize(); print("OK test_summarize")
