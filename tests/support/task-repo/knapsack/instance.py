"""One knapsack per seed, and the best value that fits it."""

import random


def make(seed):
    """The items' weights and values and the capacity, all from the seed."""
    rng = random.Random(seed)
    count = rng.randint(10, 30)
    weights = [rng.randint(1, 100) for _ in range(count)]
    values = [rng.randint(1, 100) for _ in range(count)]
    return weights, values, sum(weights) // 2


def best(weights, values, capacity):
    """The most value any set of items within the capacity holds."""
    table = [0] * (capacity + 1)
    for weight, value in zip(weights, values):
        for room in range(capacity, weight - 1, -1):
            table[room] = max(table[room], table[room - weight] + value)
    return table[capacity]
