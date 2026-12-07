"""Write a small STEP (AP214) solid with planar faces, the way CAD programs export them."""


def brep_step(vertices, faces, name='parca', colors=None):
    """`faces` are vertex index lists, counter-clockwise seen from outside the solid. `colors` maps 'solid' or a
    face index to an (r, g, b) colour (0…1), written as AP214 styled items the way CAD programs colour parts."""
    lines = []
    count = [0]

    def add(text):
        count[0] += 1
        lines.append(f'#{count[0]}={text};')
        return count[0]

    def sub(a, b): return tuple(x - y for x, y in zip(a, b))
    def norm(v):
        length = sum(x * x for x in v) ** 0.5
        return tuple(x / length for x in v)
    def fmt(v): return '(' + ','.join(f'{x:.6f}' for x in v) + ')'

    points = [add(f"CARTESIAN_POINT('',{fmt(v)})") for v in vertices]
    vertex_ids = [add(f"VERTEX_POINT('',#{p})") for p in points]
    edges = {}
    def edge(i, j):
        key = (min(i, j), max(i, j))
        if key not in edges:
            a, b = key
            direction = sub(vertices[b], vertices[a])
            length = sum(x * x for x in direction) ** 0.5
            d = add(f"DIRECTION('',{fmt(norm(direction))})")
            vec = add(f"VECTOR('',#{d},{length:.6f})")
            line = add(f"LINE('',#{points[a]},#{vec})")
            edges[key] = add(f"EDGE_CURVE('',#{vertex_ids[a]},#{vertex_ids[b]},#{line},.T.)")
        return edges[key], (i, j) == (min(i, j), max(i, j))

    face_ids = []
    for face in faces:
        oriented = []
        for k, i in enumerate(face):
            j = face[(k + 1) % len(face)]
            e, forward = edge(i, j)
            oriented.append(add(f"ORIENTED_EDGE('',*,*,#{e},{'.T.' if forward else '.F.'})"))
        loop = add("EDGE_LOOP('',(" + ','.join(f'#{o}' for o in oriented) + '))')
        bound = add(f"FACE_OUTER_BOUND('',#{loop},.T.)")
        # Newell normal of the polygon
        n = [0.0, 0.0, 0.0]
        for k, i in enumerate(face):
            a, b = vertices[i], vertices[face[(k + 1) % len(face)]]
            n[0] += (a[1] - b[1]) * (a[2] + b[2]); n[1] += (a[2] - b[2]) * (a[0] + b[0]); n[2] += (a[0] - b[0]) * (a[1] + b[1])
        normal = add(f"DIRECTION('',{fmt(norm(n))})")
        ref = add(f"DIRECTION('',{fmt(norm(sub(vertices[face[1]], vertices[face[0]])))})")
        place = add(f"AXIS2_PLACEMENT_3D('',#{points[face[0]]},#{normal},#{ref})")
        plane = add(f"PLANE('',#{place})")
        face_ids.append(add(f"ADVANCED_FACE('',(#{bound}),#{plane},.T.)"))
    shell = add("CLOSED_SHELL('',(" + ','.join(f'#{f}' for f in face_ids) + '))')
    solid = add(f"MANIFOLD_SOLID_BREP('',#{shell})")
    origin = add("CARTESIAN_POINT('',(0.,0.,0.))")
    dz = add("DIRECTION('',(0.,0.,1.))")
    dx = add("DIRECTION('',(1.,0.,0.))")
    axis = add(f"AXIS2_PLACEMENT_3D('',#{origin},#{dz},#{dx})")
    mm = add("( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) )")
    rad = add("( NAMED_UNIT(*) PLANE_ANGLE_UNIT() SI_UNIT($,.RADIAN.) )")
    sr = add("( NAMED_UNIT(*) SI_UNIT($,.STERADIAN.) SOLID_ANGLE_UNIT() )")
    unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-07),#{mm},'distance_accuracy_value','')")
    ctx = add(f"( GEOMETRIC_REPRESENTATION_CONTEXT(3) GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc})) GLOBAL_UNIT_ASSIGNED_CONTEXT((#{mm},#{rad},#{sr})) REPRESENTATION_CONTEXT('','') )")
    rep = add(f"ADVANCED_BREP_SHAPE_REPRESENTATION('',(#{solid},#{axis}),#{ctx})")
    styled = []
    for target, rgb in (colors or {}).items():
        colour = add("COLOUR_RGB(''," + ','.join(f'{c:.4f}' for c in rgb) + ")")
        fill_colour = add(f"FILL_AREA_STYLE_COLOUR('',#{colour})")
        fill = add(f"FILL_AREA_STYLE('',(#{fill_colour}))")
        area = add(f"SURFACE_STYLE_FILL_AREA(#{fill})")
        side = add(f"SURFACE_SIDE_STYLE('',(#{area}))")
        usage = add(f"SURFACE_STYLE_USAGE(.BOTH.,#{side})")
        assignment = add(f"PRESENTATION_STYLE_ASSIGNMENT((#{usage}))")
        styled.append(add(f"STYLED_ITEM('color',(#{assignment}),#{solid if target == 'solid' else face_ids[target]})"))
    if styled:
        add("MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION(''," + '(' + ','.join(f'#{s}' for s in styled) + f'),#{ctx})')
    app = add("APPLICATION_CONTEXT('automotive design')")
    add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app})")
    pctx = add(f"PRODUCT_CONTEXT('',#{app},'mechanical')")
    product = add(f"PRODUCT('{name}','{name}','',(#{pctx}))")
    formation = add(f"PRODUCT_DEFINITION_FORMATION('','',#{product})")
    dctx = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app},'design')")
    definition = add(f"PRODUCT_DEFINITION('design','',#{formation},#{dctx})")
    shape = add(f"PRODUCT_DEFINITION_SHAPE('','',#{definition})")
    add(f"SHAPE_DEFINITION_REPRESENTATION(#{shape},#{rep})")
    header = ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('sample'),'2;1');\n"
              f"FILE_NAME('{name}.step','2026-12-04T00:00:00',(''),(''),'','','');\n"
              "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n")
    return (header + '\n'.join(lines) + '\nENDSEC;\nEND-ISO-10303-21;\n').encode('ascii')


def l_bracket(width=120.0, depth=80.0, height=60.0, thickness=15.0, name='l-braket', colors=None):
    """An L-shaped prism along Y: a base plate and an upright wall at x=0. Faces 0 and 1 are the front (y=0) and
    back L; 2… the sides along the profile, starting with the bottom (z=0)."""
    w, d, h, t = width, depth, height, thickness
    profile = [(0, 0), (w, 0), (w, t), (t, t), (t, h), (0, h)]   # counter-clockwise seen from the front (-Y)
    k = len(profile)
    vertices = [(x, 0.0, z) for x, z in profile] + [(x, d, z) for x, z in profile]
    faces = [list(range(k)), [k + i for i in reversed(range(k))]]
    for i in range(k):
        j = (i + 1) % k
        faces.append([i, k + i, k + j, j])
    return brep_step(vertices, faces, name, colors)
