# Toy knapsack

Each seed is one knapsack: items with whole weights and values, and a capacity half their total weight.
Pack items whose weights sum to at most the capacity. A program scores the value it packed over the best
value that fits, averaged over the seeds. `knapsack/instance.py` makes each instance and finds its best.
