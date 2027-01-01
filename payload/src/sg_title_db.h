/* Embedded title metadata/icons for save-only games (generated). MIT. */
#ifndef SG_TITLE_DB_H
#define SG_TITLE_DB_H

typedef struct {
    const char *title_id;
    const char *name;
    const char *concept_id;
    const char *content_id;
    int kind; /* 0 = main game, 1 = add-on / extra content, 2 = app / media */
    const unsigned char *icon_jpeg;
    unsigned int icon_len;
} sg_title_db_entry;

const sg_title_db_entry *sg_title_db_find(const char *title_id);

#endif
