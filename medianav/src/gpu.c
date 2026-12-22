#include "gpu.h"
#include "gl.h"
#include "glyphs.h"
#include "log.h"

/* Places arrive in sixteenths of a pixel on a screen of 800 x 480, texels in units, on a texture of 512. */
static const char vertex_source[] = "attribute vec4 place;\n"
                                    "attribute vec4 colour;\n"
                                    "varying vec2 v_texel;\n"
                                    "varying vec4 v_colour;\n"
                                    "void main() {\n"
                                    "  v_texel = place.zw * 0.001953125;\n"
                                    "  v_colour = colour;\n"
                                    "  gl_Position = vec4(place.x * 0.00015625 - 1.0,\n"
                                    "                     1.0 - place.y * 0.00026041667, 0.0, 1.0);\n"
                                    "}\n";
static const char fragment_source[] = "precision mediump float;\n"
                                      "uniform sampler2D letters;\n"
                                      "varying vec2 v_texel;\n"
                                      "varying vec4 v_colour;\n"
                                      "void main() { gl_FragColor = v_colour * texture2D(letters, v_texel); }\n";

int gpu_shared(void)
{
    return gl_plane_taken();
}

static int prepare(HWND window)
{
    if (!gl_load())
        return 0;
    gl_plane_borrow();
    if (!gl_start(window))
        return 0;
    GLuint program = gl_program(vertex_source, fragment_source, "place", "colour", L"dashboard program");
    if (!program)
        return 0;
    glUseProgram(program);
    glUniform1i(glGetUniformLocation(program, "letters"), 0);
    GLuint texture = 0;
    glGenTextures(1, &texture);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, ATLAS_SIZE, ATLAS_SIZE, 0, GL_RGBA, GL_UNSIGNED_BYTE, glyphs_texels());
    glViewport(0, 0, gl_width, gl_height);
    glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
    glEnableVertexAttribArray(0);
    glEnableVertexAttribArray(1);
    return gl_ok(L"gpu start");
}

int gpu_start(HWND window)
{
    if (prepare(window))
        return 1;
    gpu_stop();
    return 0;
}

void gpu_stop(void)
{
    gl_stop();
    gpu_show();
    gl_unload();
}

void gpu_show(void)
{
    gl_plane_return();
    if (gl_plane_taken())
        gl_overlay(TRUE);
}

COLORREF gpu_key_colour(void)
{
    return gl_key_colour();
}

int gpu_draw(const Mesh *mesh)
{
    int top, bottom;
    if (glyphs_changed(&top, &bottom))
        glTexSubImage2D(GL_TEXTURE_2D, 0, 0, top, ATLAS_SIZE, bottom - top, GL_RGBA, GL_UNSIGNED_BYTE,
                        glyphs_texels() + top * ATLAS_SIZE * 4);
    glClear(GL_COLOR_BUFFER_BIT);
    glVertexAttribPointer(0, 4, GL_SHORT, 0, sizeof(Vertex), &mesh->vertices[0].x);
    glVertexAttribPointer(1, 4, GL_UNSIGNED_BYTE, 1, sizeof(Vertex), mesh->vertices[0].rgba);
    if (mesh->index_count)
        glDrawElements(GL_TRIANGLES, (GLsizei)mesh->index_count, GL_UNSIGNED_SHORT, mesh->indices);
    return gl_ok(L"gpu draw") && gl_swap();
}
