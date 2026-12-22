// Offline harness: same reshadefx preprocessor/parser/SPIR-V codegen flags vkBasalt 0.3.2.10 uses.
#include "effect_parser.hpp"
#include "effect_preprocessor.hpp"
#include "effect_codegen.hpp"
#include <cstdio>
#include <fstream>
#include <memory>
#include <string>
int main(int argc, char** argv) {
    if (argc < 4) { fprintf(stderr, "usage: fxc file.fx includedir out.spv\n"); return 2; }
    reshadefx::preprocessor pp;
    pp.add_macro_definition("__RESHADE__", std::to_string(INT_MAX));
    pp.add_macro_definition("__RESHADE_PERFORMANCE_MODE__", "1");
    pp.add_macro_definition("__RENDERER__", "0x20000");
    pp.add_macro_definition("BUFFER_WIDTH", "1920");
    pp.add_macro_definition("BUFFER_HEIGHT", "1080");
    pp.add_macro_definition("BUFFER_RCP_WIDTH", "(1.0 / BUFFER_WIDTH)");
    pp.add_macro_definition("BUFFER_RCP_HEIGHT", "(1.0 / BUFFER_HEIGHT)");
    pp.add_macro_definition("BUFFER_COLOR_DEPTH", "8");
    pp.add_include_path(argv[2]);
    if (!pp.append_file(argv[1])) { fprintf(stderr, "PP FAIL\n%s", pp.errors().c_str()); return 1; }
    if (!pp.errors().empty()) { fprintf(stderr, "PP: %s", pp.errors().c_str()); }
    reshadefx::parser parser;
    std::unique_ptr<reshadefx::codegen> cg(reshadefx::create_codegen_spirv(true, true, true, true));
    bool ok = parser.parse(std::move(pp.output()), cg.get());
    if (!parser.errors().empty()) fprintf(stderr, "PARSE: %s", parser.errors().c_str());
    if (!ok) return 1;
    reshadefx::module m; cg->write_result(m);
    std::ofstream(argv[3], std::ios::binary).write((const char*)m.spirv.data(), m.spirv.size()*4);
    printf("OK techniques=%zu first=%s passes=%zu textures=%zu spec_constants:", m.techniques.size(),
        m.techniques.empty() ? "-" : m.techniques[0].name.c_str(), m.techniques.empty()?0:m.techniques[0].passes.size(), m.textures.size());
    for (auto& s : m.spec_constants) printf(" %s", s.name.c_str());
    printf("\n");
    return 0;
}
