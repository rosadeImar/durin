"""Each seed is one knapsack: the program is asked once for the items it packs."""

from research.harness.candidate import CandidateInvalid

from knapsack.instance import best, make


def run_scenario(seed, target, ask_program):
    weights, values, capacity = make(seed)
    taken = ask_program({"weights": weights, "values": values, "capacity": capacity})
    if not isinstance(taken, list) or not all(type(index) is int for index in taken):
        raise CandidateInvalid("solve returns a list of item indices")
    if len(set(taken)) != len(taken) or not all(0 <= index < len(weights) for index in taken):
        raise CandidateInvalid("each index names an item, once")
    weight = sum(weights[index] for index in taken)
    if weight > capacity:
        raise CandidateInvalid("the items weigh more than the capacity", public={"over": weight - capacity})
    value = sum(values[index] for index in taken)
    return {"share": value / best(weights, values, capacity), "value": value, "items": len(taken)}


def score(rows):
    return sum(row["share"] for row in rows) / len(rows)
