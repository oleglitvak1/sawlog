"""Machine and code facts, sandbox markers and the gates of a published run (design doc step 2, sections 5 and 6).
Every read goes through a Sources object, so the tests feed fixture text for each kind of machine."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from sawlog_bench import machine

from tests import mutation_check as mc

SKIP = unittest.skipIf(os.environ.get(mc.IN_MUTATION_RUN), "inside a mutation run")

CPUINFO_BARE = "processor\t: 0\nmodel name\t: Fancy CPU @ 3.0GHz\nflags\t\t: fpu vme sse sse2 avx\nprocessor\t: 1\nmodel name\t: Other\n"
CPUINFO_VM = "processor\t: 0\nmodel name\t: Fancy CPU\nflags\t\t: fpu vme hypervisor avx\n"


def fake(files=None, commands=None, env=None, cores=8, load=(0.1, 0.2, 0.3), plat="linux"):
    files = files or {}
    commands = commands or {}
    return machine.Sources(
        read=lambda p: files.get(p),
        exists=lambda p: p in files,
        command=lambda argv: commands.get(tuple(argv)),
        env=env or {},
        cpu_count=lambda: cores,
        loadavg=lambda: load,
        platform=plat,
    )


BARE = dict(files={"/proc/cpuinfo": CPUINFO_BARE, "/proc/1/cgroup": "0::/init.scope\n", "/proc/1/environ": "HOME=/root\0PATH=/bin\0"})


@SKIP
class FactTests(unittest.TestCase):
    def test_cpu_model_linux_takes_the_first_model_name(self):
        self.assertEqual(machine.cpu_model(fake(**BARE)), "Fancy CPU @ 3.0GHz")

    def test_cpu_model_macos(self):
        src = fake(commands={("sysctl", "-n", "machdep.cpu.brand_string"): "Apple M3 Pro\n"}, plat="darwin")
        self.assertEqual(machine.cpu_model(src), "Apple M3 Pro")

    def test_unreadable_is_none_never_a_guess(self):
        src = fake()
        self.assertIsNone(machine.cpu_model(src))
        self.assertIsNone(machine.ram_bytes(src))
        self.assertIsNone(machine.governor(src))
        self.assertIsNone(machine.on_ac_power(src))
        self.assertEqual(machine.tool_version(src, "rg"), None)

    def test_ram(self):
        self.assertEqual(machine.ram_bytes(fake(files={"/proc/meminfo": "MemTotal:       16384 kB\nMemFree: 1 kB\n"})), 16384 * 1024)
        self.assertEqual(machine.ram_bytes(fake(commands={("sysctl", "-n", "hw.memsize"): "17179869184\n"}, plat="darwin")), 17179869184)

    def test_governor(self):
        p = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
        self.assertEqual(machine.governor(fake(files={p: "performance\n"})), "performance")

    def test_power_source(self):
        self.assertIs(machine.on_ac_power(fake(files={"/sys/class/power_supply/AC/online": "1\n"})), True)
        self.assertIs(machine.on_ac_power(fake(files={"/sys/class/power_supply/ACAD/online": "0\n"})), False)
        mac = lambda text: fake(commands={("pmset", "-g", "ps"): text}, plat="darwin")  # noqa: E731
        self.assertIs(machine.on_ac_power(mac("Now drawing from 'AC Power'\n -InternalBattery-0")), True)
        self.assertIs(machine.on_ac_power(mac("Now drawing from 'Battery Power'\n")), False)

    def test_tool_version_is_the_first_line_or_none(self):
        src = fake(commands={("rg", "--version"): "ripgrep 14.1.0\nfeatures:+pcre2\n"})
        self.assertEqual(machine.tool_version(src, "rg"), "ripgrep 14.1.0")

    def test_collect_has_the_documented_keys(self):
        facts = machine.collect(fake(**BARE, cores=4), tools=["rg"])
        self.assertEqual(sorted(facts), sorted([
            "platform", "architecture", "cpu_model", "cores", "ram_bytes", "python", "python_implementation",
            "governor", "on_ac_power", "load_before", "virtualization_markers", "tool_versions"]))
        self.assertEqual(facts["cores"], 4)
        self.assertEqual(facts["load_before"], [0.1, 0.2, 0.3])
        self.assertEqual(facts["tool_versions"], {"rg": None})
        self.assertEqual(facts["virtualization_markers"], [])


@SKIP
class MarkerTests(unittest.TestCase):
    def markers(self, **kw):
        return machine.virtualization_markers(fake(**kw))

    def test_bare_metal_has_none(self):
        self.assertEqual(self.markers(**BARE), [])

    def test_each_marker_alone(self):
        cases = {
            "/.dockerenv": dict(files={**BARE["files"], "/.dockerenv": ""}),
            "container variable in /proc/1/environ": dict(files={**BARE["files"], "/proc/1/environ": "A=b\0container=lxc\0"}),
            "container name in /proc/1/cgroup": dict(files={**BARE["files"], "/proc/1/cgroup": "0::/kubepods/burstable/x\n"}),
            "hypervisor flag in /proc/cpuinfo": dict(files={**BARE["files"], "/proc/cpuinfo": CPUINFO_VM}),
            "environment variable CLAUDE_CODE_REMOTE": dict(**BARE, env={"CLAUDE_CODE_REMOTE": "true"}),
            "environment variable CI": dict(**BARE, env={"CI": "true"}),
            "kern.hv_vmm_present is 1": dict(commands={("sysctl", "-n", "kern.hv_vmm_present"): "1\n"}, plat="darwin"),
        }
        for want, kw in cases.items():
            with self.subTest(want=want):
                self.assertEqual(self.markers(**kw), [want])

    def test_only_a_container_variable_counts_not_a_name_that_contains_the_word(self):
        for env in ("mycontainer=1", "container_runtime=x", "NOT_container=1"):
            with self.subTest(env=env):
                files = {**BARE["files"], "/proc/1/environ": "A=b\0%s\0" % env}
                self.assertEqual(self.markers(files=files), [])

    def test_docker_names_in_cgroup(self):
        for name in ("docker", "kubepods", "containerd", "lxc"):
            with self.subTest(name=name):
                got = self.markers(files={**BARE["files"], "/proc/1/cgroup": "12:cpu:/%s/abc\n" % name})
                self.assertEqual(got, ["container name in /proc/1/cgroup"])

    def test_a_hypervisor_word_outside_the_flags_line_is_not_a_marker(self):
        info = "model name\t: hypervisor lover\nflags\t\t: fpu\n"
        self.assertEqual(self.markers(files={**BARE["files"], "/proc/cpuinfo": info}), [])

    def test_macos_not_virtual(self):
        self.assertEqual(self.markers(commands={("sysctl", "-n", "kern.hv_vmm_present"): "0\n"}, plat="darwin"), [])

    def test_every_listed_environment_variable(self):
        for name in machine.SANDBOX_ENV:
            with self.subTest(name=name):
                self.assertEqual(self.markers(**BARE, env={name: "1"}), ["environment variable " + name])
        self.assertEqual(set(machine.SANDBOX_ENV), {"CLAUDE_CODE_REMOTE", "CODESPACES", "GITHUB_ACTIONS", "GITPOD_WORKSPACE_ID",
                                                    "KUBERNETES_SERVICE_HOST", "CI"})


@SKIP
class CodeTests(unittest.TestCase):
    def test_source_hash_is_over_sorted_names_and_contents(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b.py").write_bytes(b"two")
            (Path(d) / "a.py").write_bytes(b"one")
            (Path(d) / "notes.txt").write_bytes(b"ignored")
            want = hashlib.sha256(b"a.py\0one\0b.py\0two\0").hexdigest()
            order = ["k", "c", "m", "a", "x", "e", "q", "b", "z", "f", "p", "d"]  # no file system lists these sorted
            with tempfile.TemporaryDirectory() as d2:
                for name in order:
                    (Path(d2) / (name + ".py")).write_bytes(name.encode())
                text = b"".join(n.encode() + b".py\0" + n.encode() + b"\0" for n in sorted(order))
                self.assertEqual(machine.source_hash(d2), hashlib.sha256(text).hexdigest())
            self.assertEqual(machine.source_hash(d), want)
            (Path(d) / "a.py").write_bytes(b"One")
            self.assertNotEqual(machine.source_hash(d), want)

    def test_code_facts_clean_and_dirty(self):
        cmds = {("git", "-C", "/r", "rev-parse", "HEAD"): "abc123\n", ("git", "-C", "/r", "status", "--porcelain"): ""}
        self.assertEqual(machine.code_facts("/r", "/nonexistent", fake(commands=cmds))["dirty"], False)
        cmds[("git", "-C", "/r", "status", "--porcelain")] = " M x.py\n"
        facts = machine.code_facts("/r", "/nonexistent", fake(commands=cmds))
        self.assertEqual((facts["commit"], facts["dirty"]), ("abc123", True))

    def test_code_facts_without_git(self):
        facts = machine.code_facts("/r", "/nonexistent", fake())
        self.assertEqual((facts["commit"], facts["dirty"]), (None, None))


@SKIP
class GateTests(unittest.TestCase):
    GOOD_CODE = {"commit": "abc", "dirty": False}

    def problems(self, code=None, src=None, repeats=None, note="plugged in"):
        return machine.published_problems(src or fake(**BARE), code or self.GOOD_CODE,
                                          {"small": 7} if repeats is None else repeats, note)

    def test_all_gates_satisfied(self):
        self.assertEqual(self.problems(), [])

    def test_each_gate_alone(self):
        self.assertEqual(self.problems(code={"commit": "abc", "dirty": True}), ["the git tree is not clean"])
        self.assertEqual(self.problems(code={"commit": None, "dirty": None}), ["the git commit or tree state cannot be read"])
        self.assertEqual(self.problems(code={"commit": None, "dirty": False}), ["the git commit or tree state cannot be read"])
        self.assertEqual(self.problems(code={"commit": "abc", "dirty": None}), ["the git commit or tree state cannot be read"])
        self.assertEqual(self.problems(src=fake(files={**BARE["files"], "/.dockerenv": ""})),
                         ["this looks like a container or virtual machine (/.dockerenv)"])
        self.assertEqual(self.problems(repeats={"small": 4}), ["size small runs only 4 times, a published run needs at least 5"])
        self.assertEqual(self.problems(note=None), ["a published run needs --note, the owner's statement of the conditions"])
        self.assertEqual(self.problems(note="  "), ["a published run needs --note, the owner's statement of the conditions"])

    def test_five_repeats_is_enough(self):
        self.assertEqual(self.problems(repeats={"small": 5, "medium": 5}), [])

    def test_all_failures_are_listed(self):
        got = self.problems(code={"commit": "abc", "dirty": True}, repeats={"small": 1}, note=None)
        self.assertEqual(len(got), 3)
