import Image from 'next/image';

/**
 * The University of Zambia and Infratel, side by side, as on the iHub website.
 *
 * @param {string} label  The small line above the logos.
 */
export default function Partners({ label = 'In partnership with' }) {
  return (
    <div className="partners">
      <span className="partners__label">{label}</span>
      <span className="partners__logos">
        <Image src="/img/partners/unza.png" alt="University of Zambia" width={179} height={240} className="partners__unza" />
        <i aria-hidden="true" />
        <Image src="/img/partners/infratel.png" alt="Infratel" width={480} height={291} className="partners__infratel" />
      </span>
    </div>
  );
}
