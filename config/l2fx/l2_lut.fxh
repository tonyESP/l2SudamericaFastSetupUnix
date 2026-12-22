// L2 LUT (l2lut) core - 3D colour LUT from a PNG strip, for in-game A/B of grade candidates.
//
// Why: vkBasalt's built-in "lut" effect reads ONE lutFile for every A/B variant (config keys are global), so a
// candidate grade needs its own effect. Each wrapper (l2_lut_<name>.fx) defines L2LUT_SOURCE / L2LUT_SIZE and
// includes this file. The strip is written by `scripts/gen_color_lut.py png` (the launcher ensures it before
// --ab: vkBasalt crashes on a missing texture file and silently rescales one of the wrong size).
// Layout: L2LUT_SIZE slices (blue) of L2LUT_SIZE x L2LUT_SIZE texels side by side; x = red, y = green.
// Sampling: hardware bilinear inside the red/green tile of the two nearest blue slices, then lerp = trilinear,
// identical to vkBasalt lut.frag on a .cube (tests/test_grade_ab.py mirrors it in Python).

texture L2LUT_ColorTex : COLOR;
texture L2LUT_StripTex < source = L2LUT_SOURCE; > { Width = L2LUT_SIZE * L2LUT_SIZE; Height = L2LUT_SIZE; Format = RGBA8; };

sampler L2LUT_Color { Texture = L2LUT_ColorTex; };
sampler L2LUT_Strip { Texture = L2LUT_StripTex; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = POINT;
                      AddressU = CLAMP; AddressV = CLAMP; };

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

float3 L2LUT_Slice(float2 rg, float slice)
{
    const float n = L2LUT_SIZE;
    float2 uv = float2((slice * n + rg.x + 0.5) / (n * n), (rg.y + 0.5) / n);
    return tex2Dlod(L2LUT_Strip, float4(uv, 0.0, 0.0)).rgb;
}

float3 PS_L2Lut(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    const float n = L2LUT_SIZE;
    float3 c = saturate(tex2Dlod(L2LUT_Color, float4(uv, 0.0, 0.0)).rgb) * (n - 1.0);
    float b0 = floor(c.b);
    float b1 = min(b0 + 1.0, n - 1.0);
    return lerp(L2LUT_Slice(c.rg, b0), L2LUT_Slice(c.rg, b1), c.b - b0);
}

technique L2Lut
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_L2Lut; }
}
