import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

from .clients import picture
from .core import ProtocolError, DeliveryUnknown, Unavailable, read, tool_assisted
from .resources import image_package, image_row
from .image_contract import resolve_image_size, single_turn_runtime, single_turn_system


def sample_render(answer, folder):
    first, separator, source = answer.strip().partition("\n")
    if first != "ROUTE=svg" or not separator or len(source)>100000 or "<!" in source:
        raise ProtocolError("Sample expects ROUTE=svg followed by SVG source")
    root = ET.fromstring(source)
    tag = lambda e: e.tag.rsplit("}",1)[-1]
    if tag(root)!="svg" or any(root.get(k)!="64" for k in ("width","height")):
        raise ProtocolError("The sample requires a 64 by 64 SVG")
    image = Image.new("RGB",(64,64),"white")
    draw = ImageDraw.Draw(image)
    for el in root:
        if tag(el)!="rect" or len(el) or not set(el.attrib)<={"x","y","width","height","fill"}:
            raise ProtocolError("Only simple filled SVG rectangles are supported by the offline example")
        def pixels(key,default):
            value = el.get(key,default)
            return round(float(value[:-1])*64/100) if value.endswith("%") else round(float(value))
        x,y = pixels("x","0"),pixels("y","0")
        width,height = pixels("width","0"),pixels("height","0")
        if width>0 and height>0:
            draw.rectangle((x,y,x+width-1,y+height-1),fill=el.get("fill","black"))
    (folder/"answer.svg").write_text(source)
    target = folder/"candidate.png"
    image.save(target)
    return target


def answer_image(cfg,row,bound,directory,track,complete):
    if row["source"]=="sample-pixels":
        answer = complete([{"type":"text","text":bound["instruction"]+" Use literal SVG rect elements. No Markdown."}])
        return sample_render(answer,directory)
    sys.dont_write_bytecode = True
    hub = image_package(cfg)
    sys.path.insert(0,str(hub/"private_code"))
    from render_bridge import AstraRenderer
    from runtime import parse_answer, run_case, TechnicalError
    system_config = read(hub/"configs/project.json")["generation"]
    system = (hub/system_config["system_prompt_file"]).read_text()
    row_data = dict(image_row(cfg,row))
    row_data["input_images"] = [a["path"] for a in bound["assets"]]
    input_size = None
    if row_data["input_images"]:
        with Image.open(row_data["input_images"][0]) as im:
            input_size = im.size
    size = resolve_image_size(row_data, input_size, row.get("output_spec"))
    renderer = AstraRenderer()
    renderer.backends = tuple(system_config["allowed_code_backends"])
    if hasattr(renderer,"check_runtime"):
        try:
            renderer.check_runtime()
        except (OSError, RuntimeError) as exc:
            raise Unavailable(str(exc)) from exc
    transport_errors = []
    class Author:
        def complete(self, packet):
            visible = {**packet,"task":{**packet["task"],"images":[f"input-{i+1}" for i,_ in enumerate(packet["task"]["images"])]}}
            content = [{"type":"text","text":json.dumps(visible,ensure_ascii=False)}]
            content.extend(picture(path) for path in packet["task"]["images"])
            try:
                return complete(content), {}
            except DeliveryUnknown as exc:
                transport_errors.append(exc)
                raise
    if tool_assisted(track):
        result = run_case(row_data,directory/"tool-assisted",Author(),renderer,system,{"size":list(size),"pil_background_policy":system_config["pil_background_policy"]})
        if transport_errors:
            raise transport_errors[0]
        if result["status"] != "succeeded":
            raise ProtocolError(result["status"]+"; inspect tool-assisted/record.json")
        return Path(result["final_image"])
    # Unlike native sequential edits this track presents every public instruction once.
    packet = {"system":single_turn_system(system),
              "task":{"instruction":row_data["prompt"],"turns":row_data.get("turns",[]),"images":row_data["input_images"]},
              "runtime":single_turn_runtime(renderer.backends, size, bool(row_data["input_images"]), system_config["pil_background_policy"])}
    answer,_ = Author().complete(packet)
    route,code = parse_answer(answer,renderer.backends)
    (directory/"answer.txt").write_text(answer)
    output = renderer.render(code,route,directory,row_data["input_images"],size)
    with Image.open(output) as im:
        if im.size!=size or im.format!="PNG":
            raise ProtocolError("Rendered image violates the output contract")
        im.verify()
    return Path(output)
