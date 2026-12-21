#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/ip.h>
#include <netinet/tcp.h>
#include <stdint.h>
#include <stdlib.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

#ifndef TCP_THIN_LINEAR_TIMEOUTS
#define TCP_THIN_LINEAR_TIMEOUTS 16
#endif

#ifndef TCP_THIN_DUPACK
#define TCP_THIN_DUPACK 17
#endif

#define TRACKED_FD_LIMIT 1024
#define TRACKED_WORDS (TRACKED_FD_LIMIT / 64)

static uint64_t g_tcp_fds[TRACKED_WORDS];

static int (*g_orig_connect)(int, const struct sockaddr *, socklen_t) = NULL;
static int (*g_orig_setsockopt)(int, int, int, const void *, socklen_t) = NULL;
static ssize_t (*g_orig_recv)(int, void *, size_t, int) = NULL;
static ssize_t (*g_orig_recvfrom)(int, void *, size_t, int, struct sockaddr *, socklen_t *) = NULL;
static ssize_t (*g_orig_recvmsg)(int, struct msghdr *, int) = NULL;
static int (*g_orig_close)(int) = NULL;
static int (*g_orig_getaddrinfo)(const char *, const char *, const struct addrinfo *, struct addrinfo **) = NULL;
static int (*g_orig_gethostbyname_r)(const char *, struct hostent *, char *, size_t, struct hostent **, int *) = NULL;
static struct hostent *(*g_orig_gethostbyname)(const char *) = NULL;
static struct hostent *(*g_orig_gethostbyname2)(const char *, int) = NULL;
static int (*g_orig_gethostbyname2_r)(const char *, int, struct hostent *, char *, size_t, struct hostent **, int *) = NULL;

/* ABI marker checked by `l2_ctl.sh run --msn` (grep -a on the .so) so a stale
 * pre-MSN shim fails closed instead of letting MSN/Passport reach the internet.
 * Bump when the MSN redirection contract changes. Survives --strip-all (.rodata). */
__attribute__((used)) static const char g_l2_shim_abi[] = "L2_SHIM_ABI=2";

static int g_nodelay_enabled = 0;
static int g_target_port = 2106;
static int g_proxy_port = 21060;
static int g_has_target_ip = 0;
static uint32_t g_target_ip_nbo = 0;
static int g_msn_bridge_enabled = 0;
static int g_msn_target_port = 1863;
static int g_msn_proxy_port = 18630;
static int g_msn_passport_port = 0;
static uint32_t g_msn_passport_ip_nbo = 0;

static int parse_port_env(const char *name, int fallback) {
    const char *val = getenv(name);
    if (!val || val[0] == '\0') {
        return fallback;
    }
    char *end = NULL;
    errno = 0;
    long parsed = strtol(val, &end, 10);
    if (errno != 0 || end == val || *end != '\0' || parsed < 1 || parsed > 65535) {
        return -1;
    }
    return (int)parsed;
}

__attribute__((constructor))
static void l2_auth_redir_init(void) {
    int saved_errno = errno;
    g_orig_connect = dlsym(RTLD_NEXT, "connect");
    g_orig_setsockopt = dlsym(RTLD_NEXT, "setsockopt");
    g_orig_recv = dlsym(RTLD_NEXT, "recv");
    g_orig_recvfrom = dlsym(RTLD_NEXT, "recvfrom");
    g_orig_recvmsg = dlsym(RTLD_NEXT, "recvmsg");
    g_orig_close = dlsym(RTLD_NEXT, "close");
    g_orig_getaddrinfo = dlsym(RTLD_NEXT, "getaddrinfo");
    g_orig_gethostbyname_r = dlsym(RTLD_NEXT, "gethostbyname_r");
    g_orig_gethostbyname = dlsym(RTLD_NEXT, "gethostbyname");
    g_orig_gethostbyname2 = dlsym(RTLD_NEXT, "gethostbyname2");
    g_orig_gethostbyname2_r = dlsym(RTLD_NEXT, "gethostbyname2_r");

    const char *nodelay_env = getenv("L2_TCP_NODELAY");
    g_nodelay_enabled = (nodelay_env && nodelay_env[0] == '1' && nodelay_env[1] == '\0') ? 1 : 0;

    g_target_port = parse_port_env("L2_AUTH_TARGET_PORT", 2106);
    g_proxy_port = parse_port_env("L2_AUTH_PROXY_PORT", 21060);

    const char *msn_env = getenv("L2_MSN_BRIDGE");
    g_msn_bridge_enabled = (msn_env && msn_env[0] == '1' && msn_env[1] == '\0') ? 1 : 0;
    g_msn_target_port = parse_port_env("L2_MSN_TARGET_PORT", 1863);
    g_msn_proxy_port = parse_port_env("L2_MSN_PORT", 18630);
    g_msn_passport_port = parse_port_env("L2_MSN_PASSPORT_PORT", 0);
    struct in_addr pp_addr;
    if (inet_pton(AF_INET, "198.18.0.2", &pp_addr) == 1) {
        g_msn_passport_ip_nbo = pp_addr.s_addr;
    }

    const char *target_ip_env = getenv("L2_AUTH_TARGET_IP");
    if (target_ip_env && target_ip_env[0] != '\0') {
        struct in_addr addr;
        if (inet_pton(AF_INET, target_ip_env, &addr) == 1) {
            g_target_ip_nbo = addr.s_addr;
            g_has_target_ip = 1;
        }
    }
    errno = saved_errno;
}

static inline void track_tcp_fd(int fd) {
    if (fd < 0 || fd >= TRACKED_FD_LIMIT) {
        return;
    }
    uint64_t mask = UINT64_C(1) << (fd & 63);
    __atomic_or_fetch(&g_tcp_fds[fd >> 6], mask, __ATOMIC_RELAXED);
}

static inline void untrack_tcp_fd(int fd) {
    if (fd < 0 || fd >= TRACKED_FD_LIMIT) {
        return;
    }
    uint64_t mask = ~(UINT64_C(1) << (fd & 63));
    __atomic_and_fetch(&g_tcp_fds[fd >> 6], mask, __ATOMIC_RELAXED);
}

static inline int is_tracked_tcp_fd(int fd) {
    if (fd < 0 || fd >= TRACKED_FD_LIMIT) {
        return 0;
    }
    uint64_t word = __atomic_load_n(&g_tcp_fds[fd >> 6], __ATOMIC_RELAXED);
    return (word & (UINT64_C(1) << (fd & 63))) != 0;
}

static int is_tcp_stream_socket(int sockfd) {
    int sock_type = 0;
    socklen_t len = sizeof(sock_type);
    if (getsockopt(sockfd, SOL_SOCKET, SO_TYPE, &sock_type, &len) != 0) {
        return 0;
    }
    return sock_type == SOCK_STREAM;
}

static void apply_low_latency_opts(int sockfd) {
    if (!g_nodelay_enabled || !g_orig_setsockopt) {
        return;
    }
    int one = 1;
    g_orig_setsockopt(sockfd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
#ifdef TCP_QUICKACK
    g_orig_setsockopt(sockfd, IPPROTO_TCP, TCP_QUICKACK, &one, sizeof(one));
#endif
    g_orig_setsockopt(sockfd, IPPROTO_TCP, TCP_THIN_LINEAR_TIMEOUTS, &one, sizeof(one));
    g_orig_setsockopt(sockfd, IPPROTO_TCP, TCP_THIN_DUPACK, &one, sizeof(one));

    int tos = 0xb8; /* DSCP EF (46) for Wi-Fi WMM AC_VO priority */
    if (g_orig_setsockopt(sockfd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos)) < 0) {
        int lowdelay = IPTOS_LOWDELAY;
        g_orig_setsockopt(sockfd, IPPROTO_IP, IP_TOS, &lowdelay, sizeof(lowdelay));
    }
}

static inline int is_msn_dispatch_host(const char *host) {
    return g_msn_bridge_enabled && host && strcasecmp(host, "messenger.hotmail.com") == 0;
}

static inline int is_msn_passport_host(const char *host) {
    return g_msn_bridge_enabled && g_msn_passport_port > 0 &&
           host && strcasecmp(host, "nexus.passport.com") == 0;
}

/* Local sinkhole IPv4 for an MSN host, or NULL if the host is not redirected.
 * The connect() hook only rewrites these IPv4 addresses, so MSN hosts must
 * NEVER resolve to anything else (real IPv4/IPv6 would leak the Passport login). */
static inline const char *msn_sinkhole_ip(const char *host) {
    if (is_msn_dispatch_host(host)) {
        return "198.18.0.1";
    }
    if (is_msn_passport_host(host)) {
        return "198.18.0.2";
    }
    return NULL;
}

static inline void rearm_quickack(int sockfd) {
#ifdef TCP_QUICKACK
    if (g_nodelay_enabled && g_orig_setsockopt) {
        int one = 1;
        g_orig_setsockopt(sockfd, IPPROTO_TCP, TCP_QUICKACK, &one, sizeof(one));
    }
#else
    (void)sockfd;
#endif
}

int connect(int sockfd, const struct sockaddr *addr, socklen_t addrlen) {
    if (!g_orig_connect) {
        g_orig_connect = dlsym(RTLD_NEXT, "connect");
        if (!g_orig_connect) {
            errno = ENOSYS;
            return -1;
        }
    }

    int rc = 0;
    int target_handled = 0;
    int is_ipv4_tcp = 0;

    if (addr && addr->sa_family == AF_INET && addrlen >= sizeof(struct sockaddr_in)) {
        int saved_errno = errno;
        is_ipv4_tcp = is_tcp_stream_socket(sockfd);
        errno = saved_errno;
    }

    if (is_ipv4_tcp) {
        int saved_errno = errno;
        track_tcp_fd(sockfd);
        apply_low_latency_opts(sockfd);
        errno = saved_errno;

        const struct sockaddr_in *in = (const struct sockaddr_in *)addr;
        uint32_t dst_addr = ntohl(in->sin_addr.s_addr);
        int not_loopback = (dst_addr & 0xFF000000u) != 0x7F000000u;
        int ip_matches = (!g_has_target_ip || in->sin_addr.s_addr == g_target_ip_nbo);

        if (g_target_port > 0 && g_proxy_port > 0 && not_loopback && ip_matches &&
            ntohs(in->sin_port) == (uint16_t)g_target_port) {
            struct sockaddr_in local = *in;
            local.sin_port = htons((uint16_t)g_proxy_port);
            local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            rc = g_orig_connect(sockfd, (const struct sockaddr *)&local, sizeof(local));
            target_handled = 1;
        } else if (g_msn_bridge_enabled && g_msn_target_port > 0 && g_msn_proxy_port > 0 &&
                   not_loopback && ntohs(in->sin_port) == (uint16_t)g_msn_target_port) {
            struct sockaddr_in local = *in;
            local.sin_port = htons((uint16_t)g_msn_proxy_port);
            local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            rc = g_orig_connect(sockfd, (const struct sockaddr *)&local, sizeof(local));
            target_handled = 1;
        } else if (g_msn_bridge_enabled && g_msn_passport_port > 0 &&
                   g_msn_passport_ip_nbo != 0 &&
                   in->sin_addr.s_addr == g_msn_passport_ip_nbo &&
                   ntohs(in->sin_port) == 443) {
            struct sockaddr_in local = *in;
            local.sin_port = htons((uint16_t)g_msn_passport_port);
            local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            rc = g_orig_connect(sockfd, (const struct sockaddr *)&local, sizeof(local));
            target_handled = 1;
        }
    }

    if (!target_handled) {
        rc = g_orig_connect(sockfd, addr, addrlen);
    }

    if (is_ipv4_tcp) {
        int saved_errno = errno;
        apply_low_latency_opts(sockfd);
        errno = saved_errno;
    }

    return rc;
}

int setsockopt(int sockfd, int level, int optname, const void *optval, socklen_t optlen) {
    if (!g_orig_setsockopt) {
        g_orig_setsockopt = dlsym(RTLD_NEXT, "setsockopt");
        if (!g_orig_setsockopt) {
            errno = ENOSYS;
            return -1;
        }
    }

    if (level == IPPROTO_TCP && optname == TCP_NODELAY && g_nodelay_enabled) {
        int one = 1;
        (void)optval;
        (void)optlen;
        return g_orig_setsockopt(sockfd, level, optname, &one, sizeof(one));
    }

    return g_orig_setsockopt(sockfd, level, optname, optval, optlen);
}

ssize_t recv(int sockfd, void *buf, size_t len, int flags) {
    if (!g_orig_recv) {
        g_orig_recv = dlsym(RTLD_NEXT, "recv");
        if (!g_orig_recv) {
            errno = ENOSYS;
            return -1;
        }
    }

    ssize_t ret = g_orig_recv(sockfd, buf, len, flags);
    if (ret > 0 && is_tracked_tcp_fd(sockfd)) {
        int saved_errno = errno;
        rearm_quickack(sockfd);
        errno = saved_errno;
    }
    return ret;
}

ssize_t recvfrom(int sockfd, void *buf, size_t len, int flags,
                 struct sockaddr *src_addr, socklen_t *addrlen) {
    if (!g_orig_recvfrom) {
        g_orig_recvfrom = dlsym(RTLD_NEXT, "recvfrom");
        if (!g_orig_recvfrom) {
            errno = ENOSYS;
            return -1;
        }
    }

    ssize_t ret = g_orig_recvfrom(sockfd, buf, len, flags, src_addr, addrlen);
    if (ret > 0 && is_tracked_tcp_fd(sockfd)) {
        int saved_errno = errno;
        rearm_quickack(sockfd);
        errno = saved_errno;
    }
    return ret;
}

ssize_t recvmsg(int sockfd, struct msghdr *msg, int flags) {
    if (!g_orig_recvmsg) {
        g_orig_recvmsg = dlsym(RTLD_NEXT, "recvmsg");
        if (!g_orig_recvmsg) {
            errno = ENOSYS;
            return -1;
        }
    }

    ssize_t ret = g_orig_recvmsg(sockfd, msg, flags);
    if (ret > 0 && is_tracked_tcp_fd(sockfd)) {
        int saved_errno = errno;
        rearm_quickack(sockfd);
        errno = saved_errno;
    }
    return ret;
}

int close(int fd) {
    if (!g_orig_close) {
        /* Avoid dlsym recursion if invoked unexpectedly before constructor completes */
        errno = ENOSYS;
        return -1;
    }
    int rc = g_orig_close(fd);
    if (rc == 0) {
        untrack_tcp_fd(fd);
    }
    return rc;
}

int getaddrinfo(const char *node, const char *service,
                const struct addrinfo *hints, struct addrinfo **res) {
    if (!g_orig_getaddrinfo) {
        g_orig_getaddrinfo = dlsym(RTLD_NEXT, "getaddrinfo");
        if (!g_orig_getaddrinfo) {
            return EAI_SYSTEM;
        }
    }
    const char *sinkhole = msn_sinkhole_ip(node);
    if (sinkhole) {
        if (hints && hints->ai_family != AF_UNSPEC && hints->ai_family != AF_INET) {
            return EAI_NONAME; /* fail closed: no IPv6 route to the real host */
        }
        return g_orig_getaddrinfo(sinkhole, service, hints, res);
    }
    return g_orig_getaddrinfo(node, service, hints, res);
}

int gethostbyname_r(const char *name, struct hostent *ret, char *buf,
                    size_t buflen, struct hostent **result, int *h_errnop) {
    if (!g_orig_gethostbyname_r) {
        g_orig_gethostbyname_r = dlsym(RTLD_NEXT, "gethostbyname_r");
        if (!g_orig_gethostbyname_r) {
            if (result) {
                *result = NULL;
            }
            if (h_errnop) {
                *h_errnop = NO_RECOVERY;
            }
            return -1;
        }
    }
    if (is_msn_dispatch_host(name)) {
        return g_orig_gethostbyname_r("198.18.0.1", ret, buf, buflen, result, h_errnop);
    }
    if (is_msn_passport_host(name)) {
        return g_orig_gethostbyname_r("198.18.0.2", ret, buf, buflen, result, h_errnop);
    }
    return g_orig_gethostbyname_r(name, ret, buf, buflen, result, h_errnop);
}

struct hostent *gethostbyname2(const char *name, int af) {
    if (!g_orig_gethostbyname2) {
        g_orig_gethostbyname2 = dlsym(RTLD_NEXT, "gethostbyname2");
        if (!g_orig_gethostbyname2) {
            return NULL;
        }
    }
    const char *sinkhole = msn_sinkhole_ip(name);
    if (sinkhole) {
        if (af != AF_INET) {
            h_errno = HOST_NOT_FOUND;
            return NULL;
        }
        return g_orig_gethostbyname2(sinkhole, AF_INET);
    }
    return g_orig_gethostbyname2(name, af);
}

int gethostbyname2_r(const char *name, int af, struct hostent *ret, char *buf,
                     size_t buflen, struct hostent **result, int *h_errnop) {
    if (!g_orig_gethostbyname2_r) {
        g_orig_gethostbyname2_r = dlsym(RTLD_NEXT, "gethostbyname2_r");
        if (!g_orig_gethostbyname2_r) {
            if (result) {
                *result = NULL;
            }
            if (h_errnop) {
                *h_errnop = NO_RECOVERY;
            }
            return ENOSYS;
        }
    }
    const char *sinkhole = msn_sinkhole_ip(name);
    if (sinkhole) {
        if (af != AF_INET) {
            if (result) {
                *result = NULL;
            }
            if (h_errnop) {
                *h_errnop = HOST_NOT_FOUND;
            }
            return 0;
        }
        return g_orig_gethostbyname2_r(sinkhole, AF_INET, ret, buf, buflen, result, h_errnop);
    }
    return g_orig_gethostbyname2_r(name, af, ret, buf, buflen, result, h_errnop);
}

struct hostent *gethostbyname(const char *name) {
    if (!g_orig_gethostbyname) {
        g_orig_gethostbyname = dlsym(RTLD_NEXT, "gethostbyname");
        if (!g_orig_gethostbyname) {
            return NULL;
        }
    }
    if (is_msn_dispatch_host(name)) {
        return g_orig_gethostbyname("198.18.0.1");
    }
    if (is_msn_passport_host(name)) {
        return g_orig_gethostbyname("198.18.0.2");
    }
    return g_orig_gethostbyname(name);
}
