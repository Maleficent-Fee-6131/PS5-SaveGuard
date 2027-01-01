.section .rodata
.global sg_embedded_exfat_z
.global sg_embedded_exfat_z_end
.global sg_embedded_agent_z
.global sg_embedded_agent_z_end
.balign 16
sg_embedded_exfat_z:
.incbin "embedded_exfat.z"
sg_embedded_exfat_z_end:
.balign 16
sg_embedded_agent_z:
.incbin "embedded_agent.z"
sg_embedded_agent_z_end:
