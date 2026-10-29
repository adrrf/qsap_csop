import json
import math
from pathlib import Path

PROFILES_PATH = Path(__file__).resolve().parent.parent / "profiles" / "fake_profiles.json"

with open(PROFILES_PATH) as f:
    PROFILES = json.load(f)


def load_profiles(path):
    """Replace the offering profiles with those in `path` (e.g. one of the
    profiles/synthetic_k<K>.json sets). Updates PROFILES in place, so modules
    that imported it see the new offerings."""
    with open(path) as f:
        data = json.load(f)
    PROFILES.clear()
    PROFILES.update(data)
    return PROFILES


class Task:
    """A quantum circuit task, to be allocated shots across backend offerings."""

    def __init__(self, algorithm, size, shots, circuit_depth):
        self.algorithm = algorithm
        self.size = size
        self.shots = shots
        self.circuit_depth = circuit_depth  # qc.depth(), as parsed from qasm

    @classmethod
    def from_file(cls, circuit_path):
        with open(circuit_path) as f:
            data = json.load(f)

        return cls(
            algorithm=data["algorithm"],
            size=data["size"],
            shots=data["shots"],
            circuit_depth=data["circuit_depth"],
        )

    def get_profile(self, backend):
        """
        Look up the offering profile for a backend.
        """
        return PROFILES[backend]

    def execution_time(self, backend, shots):
        """
        Calculate the execution time based on the profile and circuit depth.
        """
        profile = self.get_profile(backend)

        time_per_shot_per_depth = profile["time_per_shot_per_depth"]
        base_time = profile["base_time"]

        return time_per_shot_per_depth * self.circuit_depth * shots + base_time

    def fidelity(self, backend, shots):
        """
        Calculate the fidelity based on the profile and circuit.
        """
        profile = self.get_profile(backend)
        error_per_depth = profile["error_per_depth"]

        depth_error = (error_per_depth * self.circuit_depth) ** 2
        shots_error = (1 / (2 * math.sqrt(shots))) ** 2

        return max(0.0, 1 - math.sqrt(depth_error + shots_error))

    def cost(self, backend, shots):
        """
        Calculate the cost based on the profile and circuit.
        """
        profile = self.get_profile(backend)
        beta = 0.9  # discount factor

        price_per_time = profile["price_per_time"]
        total_execution_time = self.execution_time(backend, shots)
        price = price_per_time * total_execution_time**beta

        return price

    def to_dzn(self, shots=None, step=1):
        """
        Render this task's data as MiniZinc .dzn source for model.mzn, with
        one offering per backend in PROFILES.

        `step` restricts each offering's shots to a multiple of `step`
        (must evenly divide the shot count) -- shrinking the solver's search
        space at the cost of that much precision in the allocation. Must
        evenly divide `shots`.
        """
        backends = list(PROFILES.keys())
        total_shots = shots if shots is not None else self.shots
        if total_shots % step != 0:
            raise ValueError(f"step ({step}) must evenly divide shots ({total_shots})")

        def offering_array(field):
            return ", ".join(str(PROFILES[b][field]) for b in backends)

        return "\n".join(
            [
                f"S = {total_shots};",
                f"circuit_depth = {self.circuit_depth};",
                f"STEP = {step};",
                f"OFFERING = {{ {', '.join(backends)} }};",
                f"time_per_shot_per_depth = [ {offering_array('time_per_shot_per_depth')} ];",
                f"base_time = [ {offering_array('base_time')} ];",
                f"price_per_time = [ {offering_array('price_per_time')} ];",
                f"error_per_depth = [ {offering_array('error_per_depth')} ];",
                f"waiting_time = [ {offering_array('waiting_time')} ];",
            ]
        )
