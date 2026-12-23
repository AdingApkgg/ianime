import { Link } from "react-router";
import type { card } from "../lib/popular.server";
type Card = ReturnType<typeof card>;

export function Posters({items}: {items: Card[]}) {
  return <div className="posters">{items.map(s=>
    <Link className="poster" to={"/anime/"+s.slug} key={s.slug}>
      <div><img src={s.poster} alt="" loading="lazy" referrerPolicy="no-referrer" />
        <b>#{s.position}</b>
        {s.episodes>0 ? <span>可看 {s.episodes} 集</span> :
          s.pending>0 && <span className="pending-badge">待解析 {s.pending} 集</span>}
      </div>
      <h3 title={s.title}>{s.title}</h3>
      <p>{s.year} 年 {s.score>0 && <strong>★ {s.score.toFixed(1)}</strong>}</p>
    </Link>)}</div>;
}
