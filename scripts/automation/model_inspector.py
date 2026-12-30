"""Compatible compact inspection plus safe links to the tensor explorer."""
from model_registry import REGISTRY
from model_graph import overview,tensors


def inspect(identifier):
    """Retain the original components/sample_tensors contract without values."""
    explored=overview(identifier)
    result={'model_id':identifier,'architecture':explored['architecture'],'components':[],
        'scope':'Read-only headers and configuration. Tensor values and live activations are not loaded; parameter counts describe stored tensors, not runtime VRAM.',
        'explorer':{'available':True,'page_limit':200,'hierarchy_note':explored['hierarchy_note']}}
    for component in explored['components']:
        entry=dict(component)
        if component.get('tensor_count'):
            page=tensors(identifier,component['role'],limit=10)
            entry['sample_tensors']=[{key:item[key] for key in ('name','shape','dtype')} for item in page['items']]
        result['components'].append(entry)
    if not any(entry.get('tensor_count') for entry in result['components']):
        result['note']='This adapter has no supported standalone tensor header. Its architecture and execution components are described in the registered manifest.'
    return result
