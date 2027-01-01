/* JSON-RPC 2.0 dispatch for the SaveGuard Agent (MIT). */
#ifndef SG_RPC_H
#define SG_RPC_H

#include "sg_common.h"

/* Handle one JSON-RPC request text; writes the response JSON into response.
 * http_status is set to 200 for JSON-RPC responses, 400 for parse errors. */
void sg_rpc_handle(const char *request, size_t len, sbuf *response, int *http_status);

#endif
