# Toy knapsack

Pack the most value into a knapsack. Your program is `program.py`, defining `solve(request)`. Each
scenario asks it once, with `{"weights": [...], "values": [...], "capacity": N}`, whole numbers, and it
answers with a list of item indices, each at most once, whose weights sum to at most the capacity. Any
other answer voids the grade.

A scenario's share is the value packed over the best value that fits. The score is the mean share
over the hidden scenarios: higher is better, and 1.0 is every knapsack packed at its best.
`knapsack.instance` (in target.zip, on the path) makes each instance from its seed.
