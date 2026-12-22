// L2 Atmosphere (l2atmos) - aerial perspective for Lineage 2 under vkBasalt, masked by depth.
//
// Why (docs/SHADER_ROADMAP.md §2, §6.1): high-frequency detail (sharpening) measured but was not perceived;
// large-area, low-frequency cues are. Distant geometry loses contrast and turns toward the horizon colour
// (simplified Hoffman-Preetham with per-channel extinction: blue goes first), and the band just before the
// terrain cut-off fades into that colour, which hides the pop-in.
//
// Distance without near/far: for standard D3D9 Z with near << far, z / z_edge ~= (1 - d_edge) / (1 - d).
// L2A_EDGE_1MD = raw 1 - d at the terrain cut-off, measured with the l2dp probe (4.5e-4, 2026-12-22: horizon of the Giran outskirts).
// Masks: HUD clears depth to exactly 0 and sky to exactly 1 (verified in 4 scenes): both are left untouched.
// Fog colour is LOCAL: each 32x18 cell takes the gaussian mean of the sky in its 7x7-cell neighbourhood, so a
// distant object fades into its own background (a floating fortress against a yellow sunset turned into a white
// ghost with one screen-wide colour, 2026-12-22). Where no sky is near: the global horizon-weighted sky colour,
// or L2A_DEFAULT_* without sky. Per-cell EMA over L2A_TAU seconds in persistent 32x18 textures (vkBasalt keeps
// one image per texture across frames), read back with bilinear filtering.
//
// Reference model + offline preview on real captures: scripts/atmos_model.py (tests/test_atmos.py keeps the
// defaults below, the model and the A/B config in sync). Every config key carries the L2A_ prefix.
// L2A_DEBUG = 1: world = blue fog amount (grey), HUD = dark blue, sky = estimated fog colour.

uniform float L2A_EDGE_1MD   = 0.00045;  // raw 1 - d at the terrain cut-off (4.5-4.8e-4 along the horizon)
uniform float L2A_START      = 0.40;     // haze starts at this fraction of the edge distance
uniform float L2A_DENSITY    = 0.8;      // extinction density
uniform float L2A_MAX        = 0.40;     // haze cap before the edge band
uniform float L2A_FADE_START = 0.90;     // edge band start (fraction of the edge distance)
uniform float L2A_EDGE_MAX   = 0.85;     // fog amount at the cut-off (< 1 keeps a faint ridge silhouette)
uniform float L2A_DESAT      = 0.35;     // desaturation with distance
uniform float L2A_TAU        = 0.6;      // fog colour EMA time constant (s)
uniform float L2A_FOG_DESAT  = 0.4;      // haze is whiter than the sky it is measured from
uniform float L2A_DEFAULT_R  = 0.62;     // fallback fog colour (sRGB) when no sky is visible
uniform float L2A_DEFAULT_G  = 0.68;
uniform float L2A_DEFAULT_B  = 0.75;
uniform int   L2A_DEBUG      = 0;

// No initializer: vkBasalt updates these every frame (an initializer would make them spec constants).
uniform float L2A_FrameTime < source = "frametime"; >;
uniform int L2A_FrameCount < source = "framecount"; >;

#define L2A_HUD_DEPTH 1e-6
#define L2A_SIGMA float3(0.75, 1.0, 1.35)
#define L2A_GAMMA 2.2
#define L2A_MIN_SKY 0.02
#define L2A_GRID_W 32
#define L2A_GRID_H 18
#define L2A_TAPS 8
#define L2A_LOCAL_RADIUS 3
#define L2A_LOCAL_SIGMA 2.0
#define L2A_LOCAL_MIN 0.3

texture L2A_ColorTex : COLOR;
texture L2A_DepthTex : DEPTH;
texture L2A_GridTex { Width = 32; Height = 18; Format = RGBA16F; };
texture L2A_FogCurTex { Width = 1; Height = 1; Format = RGBA16F; };
texture L2A_LocalTex { Width = 32; Height = 18; Format = RGBA16F; };
texture L2A_FogTex { Width = 32; Height = 18; Format = RGBA16F; };
texture L2A_FogPrevTex { Width = 32; Height = 18; Format = RGBA16F; };

sampler L2A_Color { Texture = L2A_ColorTex; };
sampler L2A_Depth { Texture = L2A_DepthTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2A_Grid { Texture = L2A_GridTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2A_FogCur { Texture = L2A_FogCurTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2A_Local { Texture = L2A_LocalTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2A_Fog { Texture = L2A_FogTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };
sampler L2A_FogLinear { Texture = L2A_FogTex; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = POINT; };
sampler L2A_FogPrev { Texture = L2A_FogPrevTex; MinFilter = POINT; MagFilter = POINT; MipFilter = POINT; };

void PostProcessVS(in uint id : SV_VertexID, out float4 vpos : SV_Position, out float2 uv : TEXCOORD)
{
    uv.x = (id == 2) ? 2.0 : 0.0;
    uv.y = (id == 1) ? 2.0 : 0.0;
    vpos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
}

float  sample_depth(float2 uv) { return tex2Dlod(L2A_Depth, float4(uv, 0.0, 0.0)).x; }
float3 to_lin(float3 c)        { return pow(max(c, 0.0), L2A_GAMMA); }
float3 default_fog()           { return to_lin(float3(L2A_DEFAULT_R, L2A_DEFAULT_G, L2A_DEFAULT_B)); }

// Pass 1: per grid cell, mean linear sky colour (rgb) and sky fraction (a), 8x8 taps.
float4 PS_SkyGrid(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    const float2 grid = float2(L2A_GRID_W, L2A_GRID_H);
    float2 cell = floor(uv * grid);
    float3 acc = 0.0;
    float n = 0.0;
    for (int j = 0; j < L2A_TAPS; j++)
    {
        for (int i = 0; i < L2A_TAPS; i++)
        {
            float2 tuv = (cell + (float2(i, j) + 0.5) / L2A_TAPS) / grid;
            if (sample_depth(tuv) >= 1.0)
            {
                acc += to_lin(tex2Dlod(L2A_Color, float4(tuv, 0.0, 0.0)).rgb);
                n += 1.0;
            }
        }
    }
    return float4(acc / max(n, 1.0), n / (L2A_TAPS * L2A_TAPS));
}

// Pass 2: horizon-weighted reduction to 1x1, default colour when little sky is visible.
float4 PS_FogCurrent(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float3 acc = 0.0;
    float wsum = 0.0;
    float asum = 0.0;
    for (int y = 0; y < L2A_GRID_H; y++)
    {
        float yn = (y + 0.5) / L2A_GRID_H;
        float w = 0.02 + yn * yn * yn * yn;              // horizon rows dominate
        for (int x = 0; x < L2A_GRID_W; x++)
        {
            float4 g = tex2Dlod(L2A_Grid, float4((x + 0.5) / L2A_GRID_W, yn, 0.0, 0.0));
            acc += g.rgb * g.a * w;
            wsum += g.a * w;
            asum += g.a;
        }
    }
    float3 dflt = default_fog();
    float3 sky = (wsum > 0.0) ? acc / wsum : dflt;
    sky = lerp(sky, dot(sky, float3(0.2126, 0.7152, 0.0722)), L2A_FOG_DESAT);
    float k = saturate((asum / (L2A_GRID_W * L2A_GRID_H)) / L2A_MIN_SKY);
    return float4(lerp(dflt, sky, k), 1.0);
}

// Pass 3: local fog colour per cell (gaussian mean of nearby sky), global colour where no sky is near.
float4 PS_LocalFog(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    const float2 grid = float2(L2A_GRID_W, L2A_GRID_H);
    float2 cell = floor(uv * grid);
    float3 acc = 0.0;
    float ws = 0.0;
    float gs = 0.0;
    for (int dy = -L2A_LOCAL_RADIUS; dy <= L2A_LOCAL_RADIUS; dy++)
    {
        for (int dx = -L2A_LOCAL_RADIUS; dx <= L2A_LOCAL_RADIUS; dx++)
        {
            float2 n = cell + float2(dx, dy);
            if (n.x < 0.0 || n.y < 0.0 || n.x >= grid.x || n.y >= grid.y)
                continue;
            float g = exp(-(dx * dx + dy * dy) / (2.0 * L2A_LOCAL_SIGMA * L2A_LOCAL_SIGMA));
            float4 t = tex2Dlod(L2A_Grid, float4((n + 0.5) / grid, 0.0, 0.0));
            acc += t.rgb * t.a * g;
            ws += t.a * g;
            gs += g;
        }
    }
    float3 glob = tex2Dlod(L2A_FogCur, float4(0.5, 0.5, 0.0, 0.0)).rgb;
    float3 local = (ws > 0.0) ? acc / ws : glob;
    local = lerp(local, dot(local, float3(0.2126, 0.7152, 0.0722)), L2A_FOG_DESAT);
    float trust = saturate((ws / gs) / L2A_LOCAL_MIN);
    return float4(lerp(glob, local, trust), 1.0);
}

// Pass 4: temporal EMA per cell (no flicker when the camera turns). Persistent texture content starts undefined.
float4 PS_FogEma(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float3 cur = tex2Dlod(L2A_Local, float4(uv, 0.0, 0.0)).rgb;
    float3 prev = tex2Dlod(L2A_FogPrev, float4(uv, 0.0, 0.0)).rgb;
    bool valid = all(prev >= 0.0) && all(prev <= 4.0);   // false for NaN as well
    float alpha = 1.0 - exp(-(L2A_FrameTime * 0.001) / max(L2A_TAU, 1e-3));
    if (!valid || L2A_FrameCount < 8)
        alpha = 1.0;
    return float4(lerp(prev, cur, saturate(alpha)), 1.0);
}

// Pass 5: keep this frame's EMA for the next one (a pass cannot read and write the same texture).
float4 PS_FogCopy(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    return tex2Dlod(L2A_Fog, float4(uv, 0.0, 0.0));
}

// Pass 6: composite in linear light.
float3 PS_Atmos(float4 pos : SV_Position, float2 uv : TEXCOORD) : SV_Target
{
    float3 c = tex2Dlod(L2A_Color, float4(uv, 0.0, 0.0)).rgb;
    float d = sample_depth(uv);
    float3 fog = tex2Dlod(L2A_FogLinear, float4(uv, 0.0, 0.0)).rgb;
    if (d <= L2A_HUD_DEPTH)
        return (L2A_DEBUG != 0) ? float3(0.0, 0.0, 0.3) : c;
    if (d >= 1.0)
        return (L2A_DEBUG != 0) ? pow(fog, 1.0 / L2A_GAMMA) : c;

    float rel = L2A_EDGE_1MD / max(1.0 - d, 1e-7);
    float s = saturate((rel - L2A_START) / (1.0 - L2A_START));
    float e = smoothstep(L2A_FADE_START, 1.0, rel);
    float3 haze = min(1.0 - exp(-L2A_DENSITY * L2A_SIGMA * (s * s)), L2A_MAX);
    float3 f = lerp(haze, L2A_EDGE_MAX, e);
    if (L2A_DEBUG != 0)
        return f.bbb;
    if (s <= 0.0 && e <= 0.0)
        return c;                                      // near: bit-exact pass-through

    float3 lin = to_lin(c);
    float lum = dot(lin, float3(0.2126, 0.7152, 0.0722));
    lin = lerp(lin, lum, L2A_DESAT * saturate(s / 0.75));
    lin = lin * (1.0 - f) + fog * f;
    return pow(saturate(lin), 1.0 / L2A_GAMMA);
}

technique L2Atmosphere
{
    pass { VertexShader = PostProcessVS; PixelShader = PS_SkyGrid;    RenderTarget = L2A_GridTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_FogCurrent; RenderTarget = L2A_FogCurTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_LocalFog;   RenderTarget = L2A_LocalTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_FogEma;     RenderTarget = L2A_FogTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_FogCopy;    RenderTarget = L2A_FogPrevTex; }
    pass { VertexShader = PostProcessVS; PixelShader = PS_Atmos; }
}
