"""No test may reach a live image provider.

Run 47842485006 failed at "Run repository test suite" for nothing anyone wrote: two tests
called ``generate_image`` while Commons — first in the provider chain, ordered by measured
licence-page access — was not stubbed. On the runner Commons answered, returned a picture,
and the assertion that Pixabay (or Openverse) had been asked never held. The next commit
stubbed Commons and the suite went green again, which is exactly how a flake hides: the code
looked fine, the run did not.

This test makes the rule explicit and mechanical. Every test function that calls
``generate_image`` must stub *every* provider in that function's chain, whatever the order
is today and whichever one happens to answer first. A test that forgets one fails here by
name, on every machine, instead of failing on one runner and passing on the next.
"""
import ast
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent

# Every provider ``core.images.generate_image`` can call. If the chain grows, this set grows
# with it and any call site that has not been updated says so.
CHAIN = {"_cloudflare", "_commons_still", "_pixabay_image", "_openverse_still",
         "_nvidia_flux_image", "_pollinations"}

# A provider may be stubbed at the function the chain calls, or at the module it delegates to.
ALIASES = {
    "core.openverse_images.fetch_openverse_image": "_openverse_still",
}


def _is_a_patch_call(node: ast.Call) -> bool:
    """``patch(...)``, ``mock.patch(...)`` and ``patch.object(...)`` all count."""
    target = node.func
    if isinstance(target, ast.Name):
        return target.id == "patch"
    if not isinstance(target, ast.Attribute):
        return False
    if target.attr == "patch":
        return True
    return target.attr == "object" and getattr(target.value, "attr", getattr(target.value, "id", "")) == "patch"


def _patched_names(function: ast.AST) -> set[str]:
    """Provider names this function stubs, from decorators and from patch(...) calls."""
    names = set()
    nodes = list(getattr(function, "decorator_list", [])) + list(ast.walk(function))
    for node in nodes:
        if not isinstance(node, ast.Call) or not _is_a_patch_call(node):
            continue
        for argument in node.args:
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                value = argument.value
                names.add(ALIASES.get(value, value.rsplit(".", 1)[-1]))
    return names


def _calls_generate_image(function: ast.AST) -> bool:
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            target = node.func
            if getattr(target, "id", "") == "generate_image" or getattr(target, "attr", "") == "generate_image":
                return True
    return False


class SuiteStaysOfflineTests(unittest.TestCase):
    def test_every_generate_image_call_site_stubs_the_whole_provider_chain(self):
        offenders = []
        checked = 0
        for path in sorted(TESTS.glob("test_*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for function in [node for node in ast.walk(tree)
                             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                if not _calls_generate_image(function):
                    continue
                checked += 1
                missing = CHAIN - _patched_names(function)
                if missing:
                    offenders.append(f"{path.name}::{function.name} does not stub {sorted(missing)}")

        self.assertGreater(checked, 0, "no generate_image call site was found to check")
        self.assertEqual(offenders, [], "a test can reach a live image provider:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
