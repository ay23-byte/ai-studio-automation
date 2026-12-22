"""Short, labelled Manim explainers used only for matching educational narration."""
import os
import numpy as np
from manim import (
    Arrow, Axes, BLUE, Circle, Create, Dot, DOWN, FadeIn, GREEN, LEFT, Line,
    MoveAlongPath, ORIGIN, RED, RIGHT, Scene, Text, UP, VGroup, YELLOW, config,
)


# Pick the canvas before any cameras are constructed. A black field with thin
# traces disappears in the production editors' graded black-frame scan.
config.background_color = "#254563"
_aspect = config.pixel_width / config.pixel_height
config.frame_width = 8 * max(1, _aspect)
config.frame_height = config.frame_width / _aspect


def _seconds(base):
    # All seven scenes have a four-second baseline. Scale their own
    # trajectories and holds, leaving the narration audio unchanged.
    fps = float(config.frame_rate)
    frames = int(os.getenv("PV2_TARGET_FRAMES", str(round(4 * fps))))
    if not 1 <= frames <= 120 * fps:
        raise ValueError("Invalid Manim frame budget")
    return max(1 / fps, base * frames / (4 * fps))


def title(text):
    # Keep labels inside the editors' overscan and leave room for captions.
    w, h = config.frame_width, config.frame_height
    label = Text(text, font_size=27, color="#EAF7FF")
    if label.width > w * .74:
        label.scale_to_fit_width(w * .74)
    label.move_to(UP * h * .34)
    grid = VGroup()
    for x in range(-int(w), int(w) + 1):
        grid.add(Line([x/2, -h/2, 0], [x/2, h/2, 0]))
    for y in range(-int(h), int(h) + 1):
        grid.add(Line([-w/2, y/2, 0], [w/2, y/2, 0]))
    grid.set_stroke(color="#A6D9ED", width=1, opacity=.12)
    return VGroup(grid, label)


class WaveIllustration(Scene):
    def construct(self):
        axes = Axes(x_range=[-3, 3, 1], y_range=[-1.5, 1.5, 1],
                    x_length=min(10, float(config.frame_width) * 0.82),
                    y_length=min(4, float(config.frame_height) * 0.38), tips=False).move_to(DOWN * 0.25)
        wave = axes.plot(lambda x: np.sin(x * 2), x_range=[-3, 3], color=YELLOW, stroke_width=7)
        tracer = Dot(wave.get_start(), radius=.105, color="#FFF5AE")
        axes.set_color(BLUE)
        self.add(title("SINE WAVE — CONCEPTUAL"), axes)
        self.play(Create(wave), MoveAlongPath(tracer, wave.copy()), run_time=_seconds(3),
                  rate_func=lambda t: t)
        self.wait(_seconds(1))



class CalculusExplainer(Scene):
    def construct(self):
        axes = Axes(x_range=[-2, 2, 1], y_range=[-1, 4, 1],
                    x_length=min(9, float(config.frame_width) * 0.78),
                    y_length=min(4.5, float(config.frame_height) * 0.40),
                    tips=False).move_to(DOWN * 0.25)
        curve = axes.plot(lambda x: x ** 2, x_range=[-1.8, 1.8], color=YELLOW)
        tangent = axes.plot(lambda x: 2 * x - 1, x_range=[0, 2], color=GREEN)
        point = Dot(axes.c2p(1, 1), color=RED)
        self.add(title("CALCULUS — TANGENT AND DERIVATIVE"), axes)
        self.play(Create(curve), run_time=_seconds(1.8))
        self.play(Create(tangent), FadeIn(point), run_time=_seconds(1.6))
        self.wait(_seconds(0.6))


class FieldLinesExplainer(Scene):
    def construct(self):
        positive = Circle(radius=0.32, color=RED).move_to(LEFT * 2)
        negative = Circle(radius=0.32, color=BLUE).move_to(RIGHT * 2)
        plus = Text("+", font_size=30).move_to(positive)
        minus = Text("−", font_size=30).move_to(negative)
        arrows = VGroup(*[
            Arrow(LEFT * 1.62 + UP * y, RIGHT * 1.62 + UP * y * 0.72,
                  buff=0.08, color=YELLOW, stroke_width=4)
            for y in (-1.2, -0.8, -0.4, 0.0, 0.4, 0.8, 1.2)
        ])
        self.add(title("ELECTRIC FIELD — SCHEMATIC LINES"))
        self.play(FadeIn(positive), FadeIn(negative), FadeIn(plus), FadeIn(minus), run_time=_seconds(1))
        self.play(Create(arrows), run_time=_seconds(2))
        self.wait(_seconds(1))


class FourierExplainer(Scene):
    def construct(self):
        axes = Axes(x_range=[-np.pi, np.pi, np.pi / 2], y_range=[-1.6, 1.6, 1],
                    x_length=min(9, float(config.frame_width) * 0.78),
                    y_length=min(4.5, float(config.frame_height) * 0.40),
                    tips=False).move_to(DOWN * 0.25)
        first = axes.plot(lambda x: np.sin(x), x_range=[-np.pi, np.pi], color=BLUE)
        third = axes.plot(lambda x: 0.5 * np.sin(3 * x), x_range=[-np.pi, np.pi], color=GREEN)
        combined = axes.plot(lambda x: np.sin(x) + 0.5 * np.sin(3 * x),
                             x_range=[-np.pi, np.pi], color=YELLOW)
        self.add(title("FOURIER SERIES — HARMONIC SUM"), axes)
        self.play(Create(first), Create(third), run_time=_seconds(1.6))
        self.play(Create(combined), run_time=_seconds(1.8))
        self.wait(_seconds(0.6))


class NeuralNetworkExplainer(Scene):
    def construct(self):
        layer_x = [-2.8, 0.0, 2.8]
        layer_sizes = [3, 4, 2]
        layers = []
        for x, count in zip(layer_x, layer_sizes):
            ys = np.linspace(-1.45, 1.45, count)
            layers.append([np.array([x, float(y), 0.0]) for y in ys])
        edges = []
        for left, right in zip(layers[:-1], layers[1:]):
            for start in left:
                for end in right:
                    edges.append(Line(start, end, color=BLUE, stroke_width=2))
        nodes = []
        for layer_index, layer in enumerate(layers):
            for point in layer:
                nodes.append(Circle(radius=0.16, color=GREEN if layer_index == 1 else YELLOW)
                             .move_to(point))
        self.add(title("NEURAL NETWORK — LAYERED MODEL"))
        self.play(Create(VGroup(*edges)), run_time=_seconds(1.8))
        self.play(FadeIn(VGroup(*nodes)), run_time=_seconds(1.2))
        self.wait(_seconds(1))


class ProjectileMotion(Scene):
    def construct(self):
        axes = Axes(x_range=[0, 6, 1], y_range=[0, 4, 1],
                    x_length=min(9, float(config.frame_width) * 0.78),
                    y_length=min(4.5, float(config.frame_height) * 0.40),
                    tips=False).move_to(DOWN * 0.25)
        path = axes.plot(lambda t: 0.42 * t * (6 - t), x_range=[0, 6], color=YELLOW)
        marker = Dot(axes.c2p(0, 0), color=RED)
        self.add(title("PROJECTILE MOTION — IDEALIZED"), axes)
        self.play(Create(path), run_time=_seconds(1.8))
        self.play(MoveAlongPath(marker, path), run_time=_seconds(1.8), rate_func=lambda t: t)
        self.wait(_seconds(0.4))


class VectorAddition(Scene):
    def construct(self):
        axes = Axes(x_range=[-1, 5, 1], y_range=[-1, 4, 1],
                    x_length=min(9, float(config.frame_width) * 0.78),
                    y_length=min(4.5, float(config.frame_height) * 0.40),
                    tips=False).move_to(DOWN * 0.25)
        start = axes.c2p(0, 0)
        first_end = axes.c2p(3, 0)
        result_end = axes.c2p(3, 2)
        first = Arrow(start, first_end, buff=0, color=BLUE, stroke_width=8)
        second = Arrow(first_end, result_end, buff=0, color=GREEN, stroke_width=8)
        resultant = Arrow(start, result_end, buff=0, color=YELLOW, stroke_width=8)
        self.add(title("VECTOR ADDITION — HEAD TO TAIL"), axes)
        self.play(Create(first), run_time=_seconds(0.9))
        self.play(Create(second), run_time=_seconds(0.9))
        self.play(FadeIn(resultant), run_time=_seconds(1.2))
        self.wait(_seconds(1))
