"""Items in the order given, while they fit."""


def solve(request):
    room, taken = request["capacity"], []
    for index, weight in enumerate(request["weights"]):
        if weight <= room:
            taken.append(index)
            room -= weight
    return taken
