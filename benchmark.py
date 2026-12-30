import argparse
from time import perf_counter

from documents import render, sample
from providers import QwenAdapter


def evaluate(count):
    adapter = QwenAdapter()
    correct = total = 0
    for index in range(-1, count - 1):
        expected = sample(index)
        raw = render(expected)
        start = perf_counter()
        actual, model = adapter.extract(raw)
        diff = [
            k for k, v in expected.model_dump().items() if actual.model_dump()[k] != v
        ]
        total += len(expected.model_dump())
        correct += len(expected.model_dump()) - len(diff)
        print(
            model,
            expected.number,
            round(perf_counter() - start, 2),
            "seconds. Mismatched fields",
            diff,
            flush=True,
        )
        if diff:
            print(actual, flush=True)
    print(f"{correct}/{total} exact fields on {count} synthetic PDFs using one layout.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=3)
    evaluate(parser.parse_args().count)
