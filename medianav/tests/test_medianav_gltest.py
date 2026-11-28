"""medianav/src/gltest.c under tools/cerun.py: the GL test program with libEGL.dll and libGLESv2.dll described here.

The emulated libraries answer as the unit's do on success; each test then takes one of them away or makes one call
fail, and checks what the program logs and returns. The real libraries run in the virtual unit
(test_medianav_vm.py).
"""

import importlib.util
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

MEDIANAV = Path(__file__).resolve().parents[1]
MODULE = "\\MD\\gltest.exe"
LOG = "\\MD\\gltest.log"
EGL_WIDTH, EGL_HEIGHT = 0x3057, 0x3056
GL_TRIANGLES, GL_TRIANGLE_STRIP = 4, 5

pytestmark = pytest.mark.skipif(
    not (all(shutil.which(t) for t in ("clang-20", "lld-link-20", "llvm-dlltool-20", "make", "qemu-system-mipsel"))),
    reason="clang-20, lld-link-20, llvm-dlltool-20 or qemu-system-mipsel missing",
)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, MEDIANAV / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cerun = _load("cerun")


@pytest.fixture(scope="module")
def gltest(tmp_path_factory):
    build = tmp_path_factory.mktemp("medianav-build")
    target = f"{build}/mips/gltest.exe"
    subprocess.run(["make", "-s", "-C", str(MEDIANAV), f"BUILD={build}", target], check=True, capture_output=True)
    return Path(target)


def floats(*values):
    """Argument words of single-precision values, as the soft-float build passes them."""
    return [struct.unpack("<I", struct.pack("<f", v))[0] for v in values]


def store(value):
    """An export that writes `value` to the address in argument `index` and returns 1."""

    def answer(index):
        def call(ce, args):
            ce.gdb.write(args[index], struct.pack("<i", value))
            return 1

        return call

    return answer


def text(content):
    """An export that returns the address of a NUL-terminated string."""
    return lambda ce, args: ce.put(content.encode() + b"\0")


def info_log(content):
    """glGetShaderInfoLog / glGetProgramInfoLog: copies `content` and its length."""

    def call(ce, args):
        data = content.encode()[: args[1] - 1]
        ce.gdb.write(args[3], data + b"\0")
        if args[2]:
            ce.gdb.write(args[2], struct.pack("<i", len(data)))
        return 0

    return call


def surface_size(ce, args):
    ce.gdb.write(args[3], struct.pack("<i", {EGL_WIDTH: 800, EGL_HEIGHT: 480}[args[2]]))
    return 1


def libraries(seen):
    """libEGL.dll and libGLESv2.dll answering as on success; `seen` collects the texture bytes."""

    def initialize(ce, args):
        ce.gdb.write(args[1], struct.pack("<ii", 1, 4))
        ce.gdb.write(args[2], struct.pack("<i", 4))
        return 1

    def choose(ce, args):
        ce.gdb.write(args[2], struct.pack("<I", 0xC0))
        ce.gdb.write(args[4], struct.pack("<i", 1))
        return 1

    def tex_image(ce, args):
        seen["texels"] = ce.gdb.read(args[8], 16)
        return 0

    def gen_textures(ce, args):
        ce.gdb.write(args[1], struct.pack("<I", 7))
        return 0

    egl = {
        "eglGetError": 0x3000,
        "eglGetDisplay": 1,
        "eglInitialize": initialize,
        "eglQueryString": text("ARM"),
        "eglBindAPI": 1,
        "eglChooseConfig": choose,
        "eglCreateWindowSurface": 0x5F,
        "eglCreateContext": 0xC7,
        "eglMakeCurrent": 1,
        "eglQuerySurface": surface_size,
        "eglSwapBuffers": 1,
        "eglDestroyContext": 1,
        "eglDestroySurface": 1,
        "eglTerminate": 1,
    }
    gles = dict.fromkeys(
        [
            "glViewport",
            "glClearColor",
            "glClear",
            "glShaderSource",
            "glCompileShader",
            "glAttachShader",
            "glBindAttribLocation",
            "glLinkProgram",
            "glUseProgram",
            "glUniform4f",
            "glUniform1i",
            "glVertexAttribPointer",
            "glEnableVertexAttribArray",
            "glDisableVertexAttribArray",
            "glDrawArrays",
            "glBindTexture",
            "glActiveTexture",
            "glPixelStorei",
            "glTexParameteri",
            "glReadPixels",
            "glGetError",
            "glGetUniformLocation",
        ],
        0,
    )
    gles.update(
        glGetString=text("Mali-200"),
        glCreateShader=0x11,
        glCreateProgram=0x21,
        glGetShaderiv=store(1)(2),
        glGetProgramiv=store(1)(2),
        glGetShaderInfoLog=info_log(""),
        glGetProgramInfoLog=info_log(""),
        glGenTextures=gen_textures,
        glTexImage2D=tex_image,
    )
    return {"libEGL.dll": egl, "libGLESv2.dll": gles}


def run(gltest, libs, inputs=None):
    report = cerun.run(gltest, [], MODULE, inputs, conditions=cerun.Conditions(libraries=libs))
    steps = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    return report, steps


def calls(report, name):
    return [args for called, args in report.library_calls if called == name]


def test_scenes_with_libraries_that_succeed(gltest):
    seen = {}
    report, steps = run(gltest, libraries(seen))
    assert report.exit_code == 0
    assert steps[:4] == ["start", "readback off", "entry points found", "egl 1.4"]
    assert "surface 800x480" in steps and "gl renderer Mali-200" in steps
    assert [s for s in steps if s.startswith("scene ")] == [
        f"scene {n} {what}" for n in (1, 2, 3) for what in ("drawn", "swapped")
    ]
    assert steps[-2:] == ["scenes done", "exit"]
    # Soft-float arguments in integer registers, then on the stack (glUniform4f's fifth word).
    assert [args[:4] for args in calls(report, "glClearColor")] == [
        floats(0.8, 0.4, 0.2, 1.0),
        floats(0.1, 0.2, 0.6, 1.0),
        floats(0.0, 0.0, 0.0, 1.0),
    ]
    assert [args[1:5] for args in calls(report, "glUniform4f")] == [floats(0.2, 0.9, 0.4, 1.0)]
    assert [args[:3] for args in calls(report, "glDrawArrays")] == [[GL_TRIANGLES, 0, 3], [GL_TRIANGLE_STRIP, 0, 4]]
    assert [args[:5] for args in calls(report, "glVertexAttribPointer")] == [
        [0, 2, 0x1406, 0, 8],
        [0, 2, 0x1406, 0, 16],
        [1, 2, 0x1406, 0, 16],
    ]
    assert calls(report, "glVertexAttribPointer")[2][5] == calls(report, "glVertexAttribPointer")[1][5] + 8
    assert seen["texels"] == bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 255, 255])
    assert [args[:2] for args in calls(report, "eglCreateWindowSurface")] == [[1, 0xC0]]
    assert len(calls(report, "eglSwapBuffers")) == 3
    assert not calls(report, "glReadPixels")
    assert report.calls.count("FreeLibrary") == 2
    assert report.calls.index("eglTerminate") < report.calls.index("DestroyWindow")


def test_readback_writes_each_scene_beside_the_program(gltest):
    def centre(ce, args):
        width, height, pixels = args[2], args[3], args[6]
        ce.gdb.write(pixels + (height // 2 * width + width // 2) * 4, bytes([0x12, 0x34, 0x56, 0xFF]))
        return 0

    libs = libraries({})
    libs["libGLESv2.dll"]["glReadPixels"] = centre
    report, steps = run(gltest, libs, {"\\MD\\gltest.readback": b""})
    assert report.exit_code == 0
    assert steps[1] == "readback on"
    assert [s for s in steps if "centre" in s] == [f"scene {n} centre 123456ff" for n in (1, 2, 3)]
    assert steps.index("scene 1 centre 123456ff") < steps.index("scene 1 swapped")
    for n in (1, 2, 3):
        assert len(report.files[f"\\MD\\scene-{n}.rgba"]) == 800 * 480 * 4
    assert [args[:6] for args in calls(report, "glReadPixels")] == [[0, 0, 800, 480, 0x1908, 0x1401]] * 3


def test_readback_that_cannot_be_written_is_logged_and_the_scenes_go_on(gltest):
    conditions = cerun.Conditions(libraries=libraries({}), write_limit=("\\MD", 800 * 480 * 4 + 60000))
    report = cerun.run(gltest, [], MODULE, {"\\MD\\gltest.readback": b""}, conditions=conditions)
    steps = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    assert report.exit_code == 0
    assert steps.count("readback: write failed") == 2
    assert steps.index("readback: write failed") > steps.index("scene 2 drawn")
    assert len(report.files["\\MD\\scene-1.rgba"]) == 800 * 480 * 4
    assert report.files["\\MD\\scene-2.rgba"] == b""
    assert steps[-2:] == ["scenes done", "exit"]


def test_missing_library(gltest):
    report, steps = run(gltest, {"libEGL.dll": libraries({})["libEGL.dll"]})
    assert report.exit_code == 2
    assert steps[-1] == "LoadLibraryW libGLESv2.dll failed, error 126"
    assert "CreateWindowExW" not in report.calls
    assert report.calls.count("FreeLibrary") == 1


def test_missing_export(gltest):
    libs = libraries({})
    del libs["libGLESv2.dll"]["glReadPixels"]
    report, steps = run(gltest, libs)
    assert report.exit_code == 2
    assert steps[-1] == "missing export glReadPixels"
    assert report.calls.count("FreeLibrary") == 2


def test_egl_that_refuses_to_start(gltest):
    libs = libraries({})
    libs["libEGL.dll"].update(eglInitialize=0, eglGetError=0x3001)
    report, steps = run(gltest, libs)
    assert report.exit_code == 3
    assert steps[-3:] == ["eglInitialize failed, egl error 0x3001", "failed", "exit"]
    assert "eglTerminate" in report.calls and "DestroyWindow" in report.calls
    assert not calls(report, "glClear")


@pytest.mark.parametrize(
    ("export", "answer", "last"),
    [
        ("eglGetDisplay", 0, "eglGetDisplay failed, egl error 0x3000"),
        ("eglBindAPI", 0, "eglBindAPI failed, egl error 0x3000"),
        ("eglChooseConfig", 0, "eglChooseConfig failed, egl error 0x3000"),
        ("eglCreateWindowSurface", 0, "eglCreateWindowSurface failed, egl error 0x3000"),
        ("eglCreateContext", 0, "eglCreateContext failed, egl error 0x3000"),
        ("eglMakeCurrent", 0, "eglMakeCurrent failed, egl error 0x3000"),
    ],
)
def test_each_egl_step_that_fails_is_logged(gltest, export, answer, last):
    libs = libraries({})
    libs["libEGL.dll"][export] = answer
    report, steps = run(gltest, libs)
    assert report.exit_code == 3
    assert steps[-3] == last


def test_shader_that_does_not_compile(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"].update(glGetShaderiv=store(0)(2), glGetShaderInfoLog=info_log("0:1: S0001: syntax error"))
    report, steps = run(gltest, libs)
    assert report.exit_code == 4
    assert "scene 1 swapped" in steps
    assert "vertex shader compiled 0: 0:1: S0001: syntax error" in steps
    assert "scene 2 drawn" not in steps


def test_program_that_does_not_link(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"].update(glGetProgramiv=store(0)(2), glGetProgramInfoLog=info_log("L0001 varyings"))
    report, steps = run(gltest, libs)
    assert report.exit_code == 4
    assert "flat program linked 0: L0001 varyings" in steps


def test_gl_error_and_failed_swap(gltest):
    libs = libraries({})
    libs["libGLESv2.dll"]["glGetError"] = 0x505
    report, steps = run(gltest, libs)
    assert (report.exit_code, steps[-3]) == (4, "scene 1 drawn: gl error 0x505")
    libs = libraries({})
    libs["libEGL.dll"].update(eglSwapBuffers=0, eglGetError=0x300D)
    report, steps = run(gltest, libs)
    assert (report.exit_code, steps[-3]) == (4, "eglSwapBuffers failed, egl error 0x300d")
