import random

from veritexte.fingerprint import FingerprintConfig, fingerprints, kgram_hashes, winnow


def brute_winnow(hashes, w):
    selected, last = [], -1
    for i in range(len(hashes) - w + 1):
        window = hashes[i : i + w]
        m = min(window)
        j = i + max(x for x in range(w) if window[x] == m)
        if j != last:
            selected.append((hashes[j], j))
            last = j
    return selected


def test_winnow_matches_reference_implementation():
    rng = random.Random(1)
    for _ in range(200):
        hashes = [rng.randint(0, 20) for _ in range(rng.randint(4, 60))]
        assert winnow(hashes, 4) == brute_winnow(hashes, 4)


def test_paper_example():
    hashes = [77, 74, 42, 17, 98, 50, 17, 98, 8, 88, 67, 39, 77, 74, 42, 17, 98]
    assert [h for h, _ in winnow(hashes, 4)] == [17, 17, 8, 39, 17]


def test_guarantee_shared_passage_is_always_found():
    """Tout passage commun d'au moins k + w - 1 mots partage une empreinte."""
    rng = random.Random(7)
    cfg = FingerprintConfig()
    vocab = [f"m{i}" for i in range(500)]
    for _ in range(100):
        shared = [rng.choice(vocab) for _ in range(cfg.guarantee)]
        a = [rng.choice(vocab) for _ in range(rng.randint(0, 50))] + shared + [rng.choice(vocab) for _ in range(30)]
        b = [rng.choice(vocab) for _ in range(rng.randint(0, 50))] + shared + [rng.choice(vocab) for _ in range(30)]
        fa = {h for h, _ in fingerprints(a, cfg)}
        fb = {h for h, _ in fingerprints(b, cfg)}
        assert fa & fb


def test_short_inputs():
    assert kgram_hashes(["a", "b"], 5) == []
    assert winnow([], 4) == []
    assert len(winnow([3, 1], 4)) == 1
