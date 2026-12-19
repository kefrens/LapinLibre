/* SPDX-License-Identifier: MIT */
/*
 * volume: the rabbit's loudness, for everything it plays (music, speech, sounds), set on the
 * UDA134x codec's master volume through the OSS mixer (/dev/mixer).
 *
 *   volume            prints the level the mixer is at, 0 to 100
 *   volume LEVEL      sets the level, 0 (silent) to 100 (the codec's full volume)
 *   volume -n LEVEL   prints the OSS value that LEVEL writes, and writes nothing (for the tests)
 *
 * The codec's master volume (register DATA000) is an attenuation in steps of 1 dB: 0 is full
 * volume, 61 is -60 dB, 62 and 63 are silent. ALSA shows it inverted ("Master Playback Volume",
 * 0 to 63, 63 loudest) and the OSS mixer as a percentage, which the kernel turns into the ALSA
 * value as (64 * percent) / 100.
 *
 * Levels 1 to 100 make 40 dB to 0 dB of attenuation, so that each step is heard about the same;
 * level 0 is register 62, silent. The register is never 63: LapinLibre's codec driver
 * (80-uda134x-extended-registers.patch) takes a write of 63 as the start of an extended-register
 * sequence, and the next writes would go to other registers.
 */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/soundcard.h>
#include <unistd.h>

#define MIXER "/dev/mixer"
#define ALSA_MAX 63      /* the ALSA control's largest value: no attenuation */
#define RANGE_DB 40      /* level 1's attenuation */

/* LEVEL as a whole number 0 to 100, or -1. */
static int parse_level(const char *s)
{
    char *end;
    long v;

    if (*s < '0' || *s > '9')
        return -1;
    v = strtol(s, &end, 10);
    if (*end != '\0' || v < 0 || v > 100)
        return -1;
    return (int)v;
}

/* The ALSA value (1 to 63) for a level. */
static int alsa_value(int level)
{
    if (level == 0)
        return 1; /* register 62: silent, and not 63 */
    return ALSA_MAX - ((100 - level) * RANGE_DB + 50) / 100;
}

/* The OSS percentage that the kernel turns into `value`: the smallest p with 64p/100 == value. */
static int oss_percent(int value)
{
    return (value * 100 + 63) / 64;
}

/* The level for an OSS percentage read back (the nearest; an attenuation past 40 dB is 1). */
static int level_of(int percent)
{
    int value = (percent * 64) / 100;
    int db;

    if (value > ALSA_MAX)
        value = ALSA_MAX;
    if (value <= 1)
        return 0;
    db = ALSA_MAX - value;
    if (db >= RANGE_DB)
        return 1;
    return 100 - (db * 100 + RANGE_DB / 2) / RANGE_DB;
}

int main(int argc, char **argv)
{
    int fd, level, percent, both;

    if (argc == 3 && strcmp(argv[1], "-n") == 0) {
        level = parse_level(argv[2]);
        if (level < 0)
            goto usage;
        printf("%d\n", oss_percent(alsa_value(level)));
        return 0;
    }
    if (argc > 2)
        goto usage;
    level = argc == 2 ? parse_level(argv[1]) : 0;
    if (level < 0)
        goto usage;
    fd = open(MIXER, argc == 2 ? O_WRONLY : O_RDONLY);
    if (fd < 0) {
        perror(MIXER);
        return 1;
    }
    if (argc == 2) {
        percent = oss_percent(alsa_value(level));
        both = percent | (percent << 8);
        if (ioctl(fd, SOUND_MIXER_WRITE_VOLUME, &both) < 0) {
            perror("volume: SOUND_MIXER_WRITE_VOLUME");
            close(fd);
            return 1;
        }
    } else {
        if (ioctl(fd, SOUND_MIXER_READ_VOLUME, &both) < 0) {
            perror("volume: SOUND_MIXER_READ_VOLUME");
            close(fd);
            return 1;
        }
        printf("%d\n", level_of(both & 0xff));
    }
    close(fd);
    return 0;
usage:
    fprintf(stderr, "Usage: volume [LEVEL]   (LEVEL: 0 to 100)\n       volume -n LEVEL\n");
    return 2;
}
