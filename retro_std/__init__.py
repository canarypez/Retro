"""Immutable value types and exact graph algorithms used by Retro source expressions."""
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from heapq import heappop, heappush


@dataclass(frozen=True)
class _Link:
    value: object
    tail: object


@dataclass(frozen=True)
class Stack:
    head: _Link | None = None
    size: int = 0

    def push(self, value):
        return Stack(_Link(value, self.head), self.size + 1)

    def peek(self):
        if self.head is None:
            raise ValueError("empty stack")
        return self.head.value

    def pop(self):
        self.peek()
        return Stack(self.head.tail, self.size - 1)

    def __iter__(self):
        link = self.head
        while link is not None:
            yield link.value
            link = link.tail


@dataclass(frozen=True)
class Queue:
    front: Stack = Stack()
    back: Stack = Stack()

    def enqueue(self, value):
        if not self.front.size:
            return Queue(self.front.push(value), self.back)
        return Queue(self.front, self.back.push(value))

    def peek(self):
        if not self.front.size:
            raise ValueError("empty queue")
        return self.front.peek()

    def dequeue(self):
        self.peek()
        front = self.front.pop()
        if front.size:
            return Queue(front, self.back)
        for item in self.back:
            front = front.push(item)
        return Queue(front)

    def __iter__(self):
        yield from self.front
        yield from reversed(tuple(self.back))


@dataclass(frozen=True)
class Graph:
    """Directed graph. Edges are validated when constructed by graph()."""
    vertices: tuple
    edges: tuple


@dataclass(frozen=True)
class Route:
    nodes: tuple
    cost: Fraction


def graph(vertices, edges):
    if any(not isinstance(v, str) for v in vertices) or len(set(vertices)) != len(vertices):
        raise ValueError("graph vertices must be unique names")
    names = set(vertices)
    checked = []
    for edge in edges:
        if not isinstance(edge, tuple) or len(edge) != 3:
            raise ValueError("each edge needs source, destination and cost")
        src, dst, cost = edge
        if src not in names or dst not in names:
            raise ValueError("edge refers to an undeclared vertex")
        if not isinstance(cost, Fraction) or cost < 0:
            raise ValueError("edge cost must be a nonnegative rational")
        checked.append(edge)
    return Graph(tuple(vertices), tuple(checked))


def adjacency(g):
    if not isinstance(g, Graph):
        raise ValueError("expected a graph")
    out = {node: [] for node in g.vertices}
    for src, dst, cost in g.edges:
        out[src].append((dst, cost))
    return out


def bfs(g, start):
    out = adjacency(g)
    if start not in out:
        raise ValueError(f"unknown start vertex {start!r}")
    pending = deque([start])
    seen = {start}
    order = []
    while pending:
        node = pending.popleft()
        order.append(node)
        for child, _ in out[node]:
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return tuple(order)


class NoRoute(ValueError):
    pass


def shortest(g, start, end):
    out = adjacency(g)
    if start not in out or end not in out:
        raise ValueError("unknown route endpoint")
    dist = {start: Fraction(0)}
    prev = {}
    pending = [(Fraction(0), start)]
    while pending:
        cost, node = heappop(pending)
        if cost != dist[node]:
            continue
        if node == end:
            path = [node]
            while path[-1] != start:
                path.append(prev[path[-1]])
            return Route(tuple(reversed(path)), cost)
        for child, weight in out[node]:
            candidate = cost + weight
            if child not in dist or candidate < dist[child]:
                prev[child], dist[child] = node, candidate
                heappush(pending, (candidate, child))
    raise NoRoute(f"no route from {start!r} to {end!r}")


def toposort(g):
    out = adjacency(g)
    degree = dict.fromkeys(out, 0)
    for _, dst, _ in g.edges:
        degree[dst] += 1
    ready = deque(k for k in out if degree[k] == 0)
    ordered = []
    while ready:
        node = ready.popleft()
        ordered.append(node)
        for dst, _ in out[node]:
            degree[dst] -= 1
            if not degree[dst]:
                ready.append(dst)
    if len(ordered) != len(out):
        raise ValueError("topological order requires an acyclic graph")
    return tuple(ordered)
