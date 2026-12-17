import itertools
import math

import pytest

from amr_tasks.scheduler import Order, _is_feasible, _route_cost, naive_plan, optimal_plan

POS = {
    'home': (0.0, 0.0), 'shelf_1': (2.0, 0.9), 'shelf_2': (2.0, -0.9), 'shelf_3': (-2.0, 0.9),
    'shelf_4': (-2.0, -0.9), 'packing': (3.4, 0.0), 'charger': (-3.4, 0.0),
}


def euclid(a, b):
    (x1, y1), (x2, y2) = POS[a], POS[b]
    return math.hypot(x2 - x1, y2 - y1)


def brute_force(orders, start, end, capacity):
    n = len(orders)
    stops = [(i, True) for i in range(n)] + [(i, False) for i in range(n)]
    best = math.inf
    for perm in itertools.permutations(stops):
        if _is_feasible(perm, n, capacity):
            best = min(best, _route_cost(orders, perm, start, end, euclid))
    return best


ORDERS = [
    Order('o1', 'bolts', 'shelf_3', 'packing'),
    Order('o2', 'bearings', 'shelf_2', 'packing'),
    Order('o3', 'sensors', 'shelf_4', 'charger'),
]


@pytest.mark.parametrize('capacity', [1, 2, 3])
def test_exact_matches_brute_force(capacity):
    steps, cost, method = optimal_plan(ORDERS, 'home', 'home', euclid, capacity=capacity)
    assert method.startswith('exact')
    assert cost == pytest.approx(brute_force(ORDERS, 'home', 'home', capacity))


def test_never_worse_than_naive_and_valid():
    _, naive = naive_plan(ORDERS, 'home', 'home', euclid)
    steps, cost, _ = optimal_plan(ORDERS, 'home', 'home', euclid, capacity=2)
    assert cost <= naive + 1e-9
    # every item picked before it is dropped, capacity respected
    load, carrying = 0, set()
    for s in steps:
        if s.action == 'pick':
            carrying.add(s.item)
            load += 1
            assert load <= 2
        elif s.action == 'drop':
            assert s.item in carrying
            carrying.remove(s.item)
            load -= 1
    assert not carrying and steps[-1].action == 'goto' and steps[-1].station == 'home'


def test_capacity_two_beats_naive_when_orders_share_dropoff():
    _, naive = naive_plan(ORDERS[:2], 'home', None, euclid)
    _, cost, _ = optimal_plan(ORDERS[:2], 'home', None, euclid, capacity=2)
    assert cost < naive


def test_large_instance_uses_heuristic_and_is_feasible():
    names = ['shelf_1', 'shelf_2', 'shelf_3', 'shelf_4']
    orders = [Order(f'o{i}', f'item{i}', names[i % 4], 'packing' if i % 2 else 'charger') for i in range(9)]
    steps, cost, method = optimal_plan(orders, 'home', None, euclid, capacity=2, exact_limit=7)
    assert method.startswith('greedy')
    assert sum(1 for s in steps if s.action == 'pick') == 9
    _, naive = naive_plan(orders, 'home', None, euclid)
    assert cost <= naive + 1e-9


def test_empty_orders():
    steps, cost, _ = optimal_plan([], 'home', 'charger', euclid)
    assert [s.station for s in steps] == ['charger'] and cost == pytest.approx(3.4)


def test_fleet_plan_splits_far_apart_orders():
    from amr_tasks.scheduler import Order, fleet_plan
    pos = {'r1': (0, 0), 'r2': (10, 0), 'a': (1, 0), 'b': (2, 0), 'c': (9, 0), 'd': (8, 0)}

    def dist(p, q):
        return abs(pos[p][0] - pos[q][0]) + abs(pos[p][1] - pos[q][1])
    orders = [Order('o1', 'x', 'a', 'b'), Order('o2', 'y', 'c', 'd')]
    plans, makespan, total, method = fleet_plan(orders, {'r1': 'r1', 'r2': 'r2'}, None, dist, capacity=2)
    assert set(plans) == {'r1', 'r2'}
    assert [s.station for s in plans['r1'][0]] == ['a', 'b']
    assert [s.station for s in plans['r2'][0]] == ['c', 'd']
    assert makespan == 2 and total == 4 and 'exact' in method


def test_fleet_plan_single_robot_matches_optimal():
    from amr_tasks.scheduler import Order, fleet_plan, optimal_plan
    pos = {'s': (0, 0), 'a': (3, 0), 'b': (3, 4), 'c': (0, 4)}

    def dist(p, q):
        return ((pos[p][0] - pos[q][0]) ** 2 + (pos[p][1] - pos[q][1]) ** 2) ** 0.5
    orders = [Order('o1', 'x', 'a', 'b'), Order('o2', 'y', 'c', 'b')]
    plans, makespan, total, _ = fleet_plan(orders, {'only': 's'}, None, dist, capacity=2)
    assert abs(makespan - optimal_plan(orders, 's', None, dist, 2)[1]) < 1e-9 and makespan == total
