/*
 * main.c - dmcli "getv" output -> JSON telemetry report (RDK-B)
 *
 * Runs `dmcli eRT getv <DMCLI_PATH>` itself, redirects its output to the text
 * file DMCLI_OUTPUT_FILE, reads that file back, picks a configurable list of
 * TR-181 parameters and prints:
 *
 * {
 *   "Report": [
 *     {
 *       "CollectionTime": 1733328420,
 *       "Device.WiFi.Radio.1.Channel": 6
 *     }
 *   ]
 * }
 *
 * Build:  gcc -std=c99 -Wall -Wextra -Os -o dmcli2json main.c
 * Usage:  ./dmcli2json                       (run dmcli, then report)
 *         ./dmcli2json -g Device.DeviceInfo. -p Device.DeviceInfo.UpTime
 *         ./dmcli2json -r -o sample_dmcli.txt  (skip dmcli, read file only)
 *
 * With one or more -p options the built-in list below is replaced by the
 * names given on the command line (order preserved).
 *
 * Exit codes: 0 ok, 1 usage/IO error, 2 no selected parameter found.
 */
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <fcntl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

/* ---- EDIT HERE: preconfigured dmcli command and output file ------------
 * Command run:  DMCLI_BIN DMCLI_SUBSYS getv DMCLI_PATH  > DMCLI_OUTPUT_FILE
 * DMCLI_PATH may hold several comma-separated prefixes; dmcli is run once per
 * prefix and all output is appended to the same file.
 * Each can be overridden at build time (-DDMCLI_PATH=\"Device.X.\") and
 * DMCLI_PATH / DMCLI_OUTPUT_FILE at run time with -g / -o. */
#ifndef DMCLI_BIN
#define DMCLI_BIN "dmcli"              /* looked up via PATH */
#endif
#ifndef DMCLI_SUBSYS
#define DMCLI_SUBSYS "eRT"
#endif
#ifndef DMCLI_PATH
#define DMCLI_PATH "Device.WiFi."  /* comma separated list allowed, e.g.
                                      "Device.WiFi.,Device.DeviceInfo." */
#endif
#ifndef DMCLI_OUTPUT_FILE
#define DMCLI_OUTPUT_FILE "/tmp/dmcli_output.txt"
#endif

/* ---- limits ------------------------------------------------------------ */
#define MAX_PARAMS  2048  /* parsed parameters kept in memory            */
#define MAX_SELECTED  64   /* selected names (static list + -p options)   */
#define NAME_LEN     256
#define TYPE_LEN      16
#define VALUE_LEN    256
#define LINE_LEN    1024   /* fgets buffer; longer lines are truncated    */

/* ---- EDIT HERE: optional filter (output order), NULL-terminated -----------
 * Leave it as just { NULL } to report EVERY parameter returned by dmcli for
 * DMCLI_PATH (in dmcli order). Add names to report only those, e.g.
 *     "Device.WiFi.Radio.1.Channel",
 *     "Device.WiFi.SSID.1.SSID",
 *     NULL
 * -p on the command line overrides this list for one run. */
static const char *g_default_selected[] = {
    NULL
};

typedef struct {
    char name[NAME_LEN];
    char type[TYPE_LEN];
    char value[VALUE_LEN];
} param_t;

static param_t g_params[MAX_PARAMS];
static size_t  g_nparams;

/* ---- small helpers ------------------------------------------------------ */

/* Strip leading/trailing whitespace (incl. \r\n) in place; returns s. */
static char *trim(char *s)
{
    char *start = s, *end;
    while (*start && isspace((unsigned char)*start))
        start++;
    if (start != s)
        memmove(s, start, strlen(start) + 1);
    end = s + strlen(s);
    while (end > s && isspace((unsigned char)end[-1]))
        *--end = '\0';
    return s;
}

/* Bounded copy that always NUL-terminates; returns 1 if truncated. */
static int copy_str(char *dst, size_t dstsz, const char *src, size_t srclen)
{
    size_t n = srclen < dstsz - 1 ? srclen : dstsz - 1;
    strncpy(dst, src, n);
    dst[n] = '\0';
    return n < srclen;
}

static int eq_nocase(const char *a, const char *b)
{
    for (; *a && *b; a++, b++)
        if (tolower((unsigned char)*a) != tolower((unsigned char)*b))
            return 0;
    return *a == *b;
}

static int is_numeric_type(const char *t)
{
    static const char *const k[] = { "uint", "int", "ulong", "long" };
    for (size_t i = 0; i < sizeof k / sizeof k[0]; i++)
        if (eq_nocase(t, k[i]))
            return 1;
    return 0;
}

/* Valid bare JSON integer? (optional '-', digits only). Guards the output
 * against malformed values so the JSON stays valid. */
static int is_integer_text(const char *v)
{
    if (*v == '-')
        v++;
    if (!*v)
        return 0;
    for (; *v; v++)
        if (!isdigit((unsigned char)*v))
            return 0;
    return 1;
}

/* Write s as a quoted, escaped JSON string (streams, no temp buffer). */
static void json_escape(FILE *out, const char *s)
{
    fputc('"', out);
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        switch (c) {
        case '"':  fputs("\\\"", out); break;
        case '\\': fputs("\\\\", out); break;
        case '\b': fputs("\\b", out);  break;
        case '\f': fputs("\\f", out);  break;
        case '\n': fputs("\\n", out);  break;
        case '\r': fputs("\\r", out);  break;
        case '\t': fputs("\\t", out);  break;
        default:
            if (c < 0x20)
                fprintf(out, "\\u%04x", c);
            else
                fputc(c, out);
        }
    }
    fputc('"', out);
}

/* ---- parsing ------------------------------------------------------------ */

/* Line 1: "Parameter  N name: <full name>". Returns 1 and fills name. */
static int parse_name_line(const char *line, char *name, size_t namesz)
{
    const char *p = line, *n;
    while (isspace((unsigned char)*p))
        p++;
    if (strncmp(p, "Parameter", 9) != 0)
        return 0;
    n = strstr(p, "name:");
    if (!n)
        return 0;
    n += 5;
    while (isspace((unsigned char)*n))
        n++;
    copy_str(name, namesz, n, strlen(n));
    trim(name);
    return name[0] != '\0';
}

/* Line 2: "type: <t>, value: <v>". Split on the FIRST ", value:" so commas and
 * colons inside the value survive. An empty value is legal. */
static int parse_value_line(const char *line, char *type, size_t typesz,
                            char *value, size_t valuesz)
{
    const char *t = strstr(line, "type:");
    const char *sep, *v;
    if (!t)
        return 0;
    t += 5;
    sep = strstr(t, ", value:");
    if (!sep)
        return 0;
    copy_str(type, typesz, t, (size_t)(sep - t));
    trim(type);
    v = sep + 8;
    if (*v == ' ')          /* single separator space; keep the rest intact */
        v++;
    if (copy_str(value, valuesz, v, strlen(v)))
        fprintf(stderr, "warning: value truncated to %d bytes\n", VALUE_LEN - 1);
    trim(value);
    return type[0] != '\0';
}

/* Read the whole stream, filling g_params. Returns 0 on success. */
static int parse_stream(FILE *in)
{
    char line[LINE_LEN];
    char name[NAME_LEN] = "";
    int have_name = 0;

    while (fgets(line, sizeof line, in)) {
        /* Over-long line: no newline and not EOF -> discard the remainder. */
        if (!strchr(line, '\n') && !feof(in)) {
            int ch;
            while ((ch = fgetc(in)) != '\n' && ch != EOF)
                ;
        }

        if (parse_name_line(line, name, sizeof name)) {
            if (have_name)
                fprintf(stderr, "warning: no type/value line for '%s'\n", name);
            have_name = 1;
            continue;
        }
        if (!have_name)
            continue;               /* header or noise line */

        {
            param_t *p;
            char type[TYPE_LEN], value[VALUE_LEN];

            if (!parse_value_line(line, type, sizeof type, value, sizeof value))
                continue;           /* keep waiting for the value line */
            if (g_nparams >= MAX_PARAMS) {
                fprintf(stderr, "error: more than %d parameters in input\n",
                        MAX_PARAMS);
                return -1;
            }
            p = &g_params[g_nparams++];
            copy_str(p->name, sizeof p->name, name, strlen(name));
            copy_str(p->type, sizeof p->type, type, strlen(type));
            copy_str(p->value, sizeof p->value, value, strlen(value));
            have_name = 0;
        }
    }
    if (ferror(in)) {
        perror("read error");
        return -1;
    }
    if (have_name)
        fprintf(stderr, "warning: no type/value line for '%s'\n", name);
    return 0;
}

static const param_t *find_param(const char *name)
{
    for (size_t i = 0; i < g_nparams; i++)
        if (strcmp(g_params[i].name, name) == 0)
            return &g_params[i];
    return NULL;
}

/* ---- output ------------------------------------------------------------- */

static void print_value(FILE *out, const param_t *p)
{
    if (is_numeric_type(p->type) && is_integer_text(p->value))
        fputs(p->value, out);
    else if (eq_nocase(p->type, "bool") && strcmp(p->value, "true") == 0)
        fputs("true", out);
    else if (eq_nocase(p->type, "bool") && strcmp(p->value, "false") == 0)
        fputs("false", out);
    else
        json_escape(out, p->value);
}

/* ---- dmcli execution ---------------------------------------------------- */

/* Run `dmcli <subsys> getv <prefix>` with stdout redirected to outfile
 * (mode 0600; truncated if first run, else appended). fork+exec, no shell, so the prefix cannot
 * be interpreted as shell syntax. Returns 0 on success, -1 on failure. */
static int run_dmcli(const char *prefix, const char *outfile, int append)
{
    int status;
    pid_t pid, w;

    fflush(NULL);                       /* don't duplicate buffered output */
    pid = fork();
    if (pid < 0) {
        perror("fork");
        return -1;
    }
    if (pid == 0) {                     /* child */
        int fd = open(outfile, O_WRONLY | O_CREAT | (append ? O_APPEND : O_TRUNC),
                      0600);
        if (fd < 0 || dup2(fd, STDOUT_FILENO) < 0) {
            perror(outfile);
            _exit(126);
        }
        close(fd);
        execlp(DMCLI_BIN, DMCLI_BIN, DMCLI_SUBSYS, "getv", prefix, (char *)NULL);
        perror(DMCLI_BIN);              /* only reached if exec failed */
        _exit(127);
    }
    do {
        w = waitpid(pid, &status, 0);
    } while (w < 0 && errno == EINTR);
    if (w < 0) {
        perror("waitpid");
        return -1;
    }
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        fprintf(stderr, "error: %s %s getv %s failed (status 0x%x)\n",
                DMCLI_BIN, DMCLI_SUBSYS, prefix, (unsigned)status);
        return -1;
    }
    return 0;
}

/* Split a comma-separated prefix list and run dmcli for each entry, appending
 * all output to outfile. Returns 0 only if every run succeeded. */
static int run_dmcli_list(const char *list, const char *outfile)
{
    char buf[512], *tok, *save = NULL;
    int n = 0;

    if (strlen(list) >= sizeof buf) {
        fprintf(stderr, "error: prefix list longer than %d bytes\n",
                (int)sizeof buf - 1);
        return -1;
    }
    strcpy(buf, list);                  /* length checked above */
    for (tok = strtok_r(buf, ",", &save); tok; tok = strtok_r(NULL, ",", &save)) {
        trim(tok);
        if (!*tok)
            continue;
        if (run_dmcli(tok, outfile, n > 0) != 0)
            return -1;
        n++;
    }
    if (n == 0) {
        fprintf(stderr, "error: empty prefix list\n");
        return -1;
    }
    return 0;
}

static void usage(const char *prog)
{
    fprintf(stderr,
        "usage: %s [-g <prefix>] [-o <file>] [-r] [-p <param>]...\n"
        "  -g  TR-181 prefix(es), comma separated (default %s)\n"
        "  -o  dmcli output text file   (default %s)\n"
        "  -r  don't run dmcli; just read the existing -o file\n"
        "  -p  parameter to report; repeatable, replaces built-in list\n",
        prog, DMCLI_PATH, DMCLI_OUTPUT_FILE);
}

int main(int argc, char **argv)
{
    const char *selected[MAX_SELECTED];
    size_t nsel = 0, nfound = 0;
    const char *path = DMCLI_OUTPUT_FILE;
    const char *prefix = DMCLI_PATH;
    int read_only = 0;
    FILE *in;
    int i;

    for (i = 1; i < argc; i++) {
        int has_arg = i + 1 < argc;
        if (strcmp(argv[i], "-p") == 0 && has_arg && nsel < MAX_SELECTED)
            selected[nsel++] = argv[++i];
        else if (strcmp(argv[i], "-g") == 0 && has_arg)
            prefix = argv[++i];
        else if (strcmp(argv[i], "-o") == 0 && has_arg)
            path = argv[++i];
        else if (strcmp(argv[i], "-r") == 0)
            read_only = 1;
        else {
            usage(argv[0]);
            return 1;
        }
    }
    if (nsel == 0) {
        for (size_t k = 0; g_default_selected[k] && nsel < MAX_SELECTED; k++)
            selected[nsel++] = g_default_selected[k];
    }

    if (!read_only && run_dmcli_list(prefix, path) != 0)
        return 1;
    if (!(in = fopen(path, "r"))) {
        perror(path);
        return 1;
    }
    if (parse_stream(in) != 0) {
        fclose(in);
        return 1;
    }
    fclose(in);

    printf("{\n  \"Report\": [\n    {\n      \"CollectionTime\": %lld",
           (long long)time(NULL));
    /* No filter -> report everything parsed; otherwise only the selection. */
    for (size_t k = 0; k < (nsel ? nsel : g_nparams); k++) {
        const param_t *p;
        if (nsel) {
            p = find_param(selected[k]);
            if (!p) {
                fprintf(stderr, "warning: parameter '%s' not found in input\n",
                        selected[k]);
                continue;
            }
        } else {
            p = &g_params[k];
            if (find_param(p->name) != p)   /* skip duplicate names */
                continue;
        }
        printf(",\n      ");        /* comma precedes every key but the first */
        json_escape(stdout, p->name);
        fputs(": ", stdout);
        print_value(stdout, p);
        nfound++;
    }
    printf("\n    }\n  ]\n}\n");

    if (fflush(stdout) != 0) {
        perror("write error");
        return 1;
    }
    return nfound ? 0 : 2;
}
