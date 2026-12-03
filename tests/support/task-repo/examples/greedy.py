"""Most value per weight first, while it fits."""


def solve(request):
    weights, values, room = request["weights"], request["values"], request["capacity"]
    taken = []
    for index in sorted(range(len(weights)), key=lambda i: values[i] / weights[i], reverse=True):
        if weights[index] <= room:
            taken.append(index)
            room -= weights[index]
    return taken
