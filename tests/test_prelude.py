from bogolang import acl, audit, capture, change, checks, watch, listen, netflow, traps, logs, mail, marking, meraki, report, restconf, netconf, sources, web, optics, output, radio, routes, telecom, topology, confobj, template, device, flow, net, prelude, reach, secret, snapshot, snmp, units


def test_prelude_lists_every_built_in_name() -> None:
    # prelude.__all__ is written out by hand (the type checker needs a plain list)
    expected = (net.__all__ + units.__all__ + reach.__all__ + device.__all__ + secret.__all__
                + flow.__all__ + snmp.__all__ + snapshot.__all__ + change.__all__ + audit.__all__ + confobj.__all__ + template.__all__ + acl.__all__ + logs.__all__ + routes.__all__
                + topology.__all__ + marking.__all__ + optics.__all__ + output.__all__ + radio.__all__
                + telecom.__all__ + mail.__all__ + report.__all__ + meraki.__all__ + sources.__all__ + web.__all__ + restconf.__all__ + netconf.__all__ + capture.__all__ + checks.__all__ + watch.__all__ + listen.__all__ + netflow.__all__ + traps.__all__ + ["__bogo_enter__", "Untyped"])
    assert sorted(prelude.__all__) == sorted(expected)
    assert len(expected) == len(set(expected)), "two modules export the same name"
