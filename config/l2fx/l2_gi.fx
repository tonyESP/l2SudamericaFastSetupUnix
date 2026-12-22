// L2 fake GI (l2gi) - depth-aware screen-space indirect light for Lineage 2 under vkBasalt, HUD-masked by depth.
//
// Why (docs/SHADER_ROADMAP.md §6.3): after colour, AO and glare, the missing photographic cue is indirect light:
// shadows that take the colour of their surroundings (an olive shadow on grass, not a black hole) and surfaces
// that pick up the colour of nearby surfaces. Glamarye's Fake GI does it with a plain screen blur; the offline
// preview on real captures (scripts/gi_model.py, tests/test_gi.py keep both in sync) showed why that is wrong
// here: the tree behind a dwarf tinted his red leather olive and its fill washed dark armour grey. Rules:
//   * Environment E = joint bilateral gather (2x2 taps per level) of a 1/16, 1/32, 1/64 pyramid of linear colour
//     and log depth -ln(1 - d), each tap weighted by a Gaussian in log z (L2G_SIGMA): light only bounces between
//     surfaces at a similar distance. HUD (depth 0) and sky (depth 1) never feed it and are never modified.
//   * Bleeding: pixel x E's chroma (bounce light x albedo, clamped +-L2G_CAP), luma kept, strength
//     L2G_BLEED x (1 - luma / luma(E)): lit surfaces are left alone. Each channel stays between the pixel's own
//     chroma and E's (green on green does not over-saturate; a tint relative to the scene mean was tried first
//     and turned big grey objects on grass magenta).
//   * Fill: deep shadows (luma / luma(E) from L2G_DEEP_HI down to L2G_DEEP_LO) receive L2G_FILL x luma(E) with
//     their own hue (indirect light x albedo): dark materials stay their colour, pure black takes E's hue.
// Chain position: after SMAA, before l2bloom and the LUT (the grade sees the bounce like any other light).
// L2G_DEBUG = 1: the environment E alone (HUD dark blue).

uniform float L2G_BLEED = 1.0;   // hue shift toward the environment, x (1 - luma / env luma)
uniform float L2G_FILL  = 0.12;  // deep shadows receive this fraction of the environment's light
uniform float L2G_SIGMA = 0.35;  // depth tolerance of a bounce, in log z (0.35 ~ +-40 % distance)
uniform int   L2G_DEBUG = 0;

#define L2G_HUD_DEPTH 1e-6
#define L2G_CAP 0.50
#define L2G_DEEP_LO 0.10
#define L2G_DEEP_HI 0.45
#define L2G_HUE_FLOOR 0.03
#define L2G_MIN_WEIGHT 1e-4
#define L2G_GAMMA 2.2
#define L2G_LUMA float3(0.2126, 0.7152, 0.0722)

texture L2G_ColorTex : COLOR;
texture L2G_DepthTex : DEPTH;
// C = (premultiplied linear rgb, world coverage) means; Z = coverage x log z means
texture L2G_C0Tex { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = RGBA16F; };
texture L2G_Z0Tex { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = R16F; };
texture L2G_C1Tex { Width = BUFFER_WIDTH / 8; Height = BUFFER_HEIGHT / 8; Format = RGBA16F; };
texture L2G_Z1Tex { Width = BUFFER_WIDTH / 8; Height = BUFFER_HEIGHT / 8; Format = R16F; };
texture L2G_C2Tex { Width = BUFFER_WIDTH / 16; Height = BUFFER_HEIGHT / 16; Format = RGBA16F; };
texture L2G_Z2Tex { Width = BUFFER_WIDTH / 16; Height = BUFFER_HEIGHT / 16; Format = R16F; };
texture L2G_C3Tex { Width = BUFFER_WIDTH / 32; Height = BUFFER_HEIGHT / 32; Format = RGBA16F; };
texture L2G_Z3Tex { Width = BUFFER_WIDTH / 32; Height = BUFFER_HEIGHT / 32; Format = R16F; };
texture L2G_C4Tex { Width = BUFFER_WIDTH / 64; Height = BUFFER_HEIGHT / 64; Format = RGBA16F; };
texture L2G_Z4Tex { Width = BUFFER_WIDTH / 64; Height = BUFFER_HEIGHT / 64; Format = R16F; };

sampler L2G_Color { Texture = L2G_ColorTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2G_Depth { Texture = L2G_DepthTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
// LINEAR samplers average 2x2 texels for the downsample; POINT samplers read exact texels for the gather
#define L2G_SAMPLERS(name) \
    sampler L2G_##name##L { Texture = L2G_##name##Tex; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = POINT; \
                            AddressU = CLAMP; AddressV = CLAMP; }; \
    sampler L2G_##name { Texture = L2G_##name##Tex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; \
                         AddressU = CLAMP; AddressV = CLAMP; };
L2G_SAMPLERS(C0)
L2G_SAMPLERS(Z0)
L2G_SAMPLERS(C1)
L2G_SAMPLERS(Z1)
L2G_SAMPLERS(C2)
L2G_SAMPLERS(Z2)
L2G_SAMPLERS(C3)
L2G_SAMPLERS(Z3)
L2G_SAMPLERS(C4)
L2G_SAMPLERS(Z4)

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

static const float2 L2G_PX = float2(1.0 / BUFFER_WIDTH, 1.0 / BUFFER_HEIGHT);

float  sample_depth(float2 uv) { return tex2Dlod(L2G_Depth, float4(uv, 0.0, 0.0)).x; }
float3 to_lin(float3 c)        { return pow(max(c, 0.0), L2G_GAMMA); }
bool   is_world(float d)       { return d > L2G_HUD_DEPTH && d < 1.0; }
float  log_z(float d)          { return -log(max(1.0 - d, 1e-9)); }

// Pass 1 (1/4 res, two targets): 4x4 block means of world linear colour, coverage and log depth.
void PS_Prep(float4 pos : SV_Position, float2 uv : TEXCOORD, out float4 c : SV_Target0, out float4 z : SV_Target1)
{
    float2 base = floor(pos.xy) * 4.0;
    float4 acc = 0.0;
    float zs = 0.0;
    [unroll] for (int j = 0; j < 4; j++)
    {
        [unroll] for (int i = 0; i < 4; i++)
        {
            float2 tuv = (base + float2(i, j) + 0.5) * L2G_PX;
            float d = sample_depth(tuv);
            if (is_world(d))
            {
                acc += float4(to_lin(tex2Dlod(L2G_Color, float4(tuv, 0.0, 0.0)).rgb), 1.0);
                zs += log_z(d);
            }
        }
    }
    c = acc / 16.0;
    z = float4(zs / 16.0, 0.0, 0.0, 1.0);
}

// Passes 2-5: halve both pyramids (one bilinear tap at the shared corner = mean of the 2x2 block).
#define L2G_DOWN(n, src) \
void PS_Down##n(float4 pos : SV_Position, float2 uv : TEXCOORD, out float4 c : SV_Target0, out float4 z : SV_Target1) \
{ \
    c = tex2Dlod(L2G_C##src##L, float4(uv, 0.0, 0.0)); \
    z = float4(tex2Dlod(L2G_Z##src##L, float4(uv, 0.0, 0.0)).x, 0.0, 0.0, 1.0); \
}
L2G_DOWN(1, 0)
L2G_DOWN(2, 1)
L2G_DOWN(3, 2)
L2G_DOWN(4, 3)

// Joint bilateral gather of one level: 2x2 bilinear taps, each x Gaussian(log z difference) (== Pyramid.gather).
void gather(sampler c_s, sampler z_s, float2 tsize, float2 uv, float z, inout float3 acc, inout float ws)
{
    float2 f = uv * tsize - 0.5;
    float2 t0 = floor(f);
    [unroll] for (int j = 0; j < 2; j++)
    {
        [unroll] for (int i = 0; i < 2; i++)
        {
            float2 t = t0 + float2(i, j);
            float2 w2 = 1.0 - abs(t - f);
            float2 tuv = (t + 0.5) / tsize;
            float4 c = tex2Dlod(c_s, float4(tuv, 0.0, 0.0));
            if (c.a > 0.0)
            {
                float dz = (z - tex2Dlod(z_s, float4(tuv, 0.0, 0.0)).x / c.a) / L2G_SIGMA;
                float k = w2.x * w2.y * exp(-0.5 * dz * dz);
                acc += k * c.rgb;
                ws += k * c.a;
            }
        }
    }
}

// New linear colour of a world pixel given its environment (== gi_model.shade); returns lin when untouched.
float3 shade(float3 lin, float3 env)
{
    float el = dot(env, L2G_LUMA);
    if (el <= 1e-6)
        return lin;
    float ll = dot(lin, L2G_LUMA);
    float r = ll / el;
    float wsh = saturate(1.0 - r);
    float sw = smoothstep(0.0, 1.0, saturate((L2G_DEEP_HI - r) / (L2G_DEEP_HI - L2G_DEEP_LO)));
    if (wsh <= 0.0 && sw <= 0.0)
        return lin;
    float fill = L2G_FILL * sw * el;
    float3 echroma = env / el;
    if (ll <= 1e-6)
        return fill * echroma;
    float3 b = lin * (1.0 + L2G_BLEED * wsh * (clamp(echroma, 1.0 - L2G_CAP, 1.0 + L2G_CAP) - 1.0));
    b *= ll / dot(b, L2G_LUMA);
    float3 own = lin / ll;
    b = ll * clamp(b / ll, min(own, echroma), max(own, echroma));
    b *= ll / dot(b, L2G_LUMA);
    float a = min(ll / (L2G_HUE_FLOOR * el), 1.0);
    return b + fill * ((1.0 - a) * echroma + a * b / ll);
}

#define L2G_TSIZE(div) float2(int(BUFFER_WIDTH / div), int(BUFFER_HEIGHT / div))

float3 PS_GI(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float3 col = tex2Dlod(L2G_Color, float4(uv, 0.0, 0.0)).rgb;
    float d = sample_depth(uv);
    if (!is_world(d))
        return (L2G_DEBUG == 1 && d <= L2G_HUD_DEPTH) ? float3(0.0, 0.0, 0.25) : col;
    float z = log_z(d);
    float3 acc = 0.0;
    float ws = 0.0;
    gather(L2G_C2, L2G_Z2, L2G_TSIZE(16), uv, z, acc, ws);
    gather(L2G_C3, L2G_Z3, L2G_TSIZE(32), uv, z, acc, ws);
    gather(L2G_C4, L2G_Z4, L2G_TSIZE(64), uv, z, acc, ws);
    if (ws <= L2G_MIN_WEIGHT)
        return L2G_DEBUG == 1 ? 0.0 : col;
    float3 env = acc / ws;
    if (L2G_DEBUG == 1)
        return pow(saturate(env), 1.0 / L2G_GAMMA);
    float3 lin = to_lin(col);
    float3 res = shade(lin, env);
    return all(res == lin) ? col : pow(saturate(res), 1.0 / L2G_GAMMA);
}

technique L2GI
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_Prep;  RenderTarget0 = L2G_C0Tex; RenderTarget1 = L2G_Z0Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down1; RenderTarget0 = L2G_C1Tex; RenderTarget1 = L2G_Z1Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down2; RenderTarget0 = L2G_C2Tex; RenderTarget1 = L2G_Z2Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down3; RenderTarget0 = L2G_C3Tex; RenderTarget1 = L2G_Z3Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Down4; RenderTarget0 = L2G_C4Tex; RenderTarget1 = L2G_Z4Tex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_GI; }
}
